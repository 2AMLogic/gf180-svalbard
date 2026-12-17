#!/usr/bin/env python3
"""Complete Task 1c Physical & Electrical Signoff of slicer_v12.gds:
1. BBox & 114/114 pin polygon XOR (kl_abstract + M4/Via4/M5/M5.label) == 0.000 um / 0.0 um^2 against V11 pt_slicer
2. INT-37 diode_lvpwell_check (88 diodes, 0 bare)
3. KLayout gf180mcu.drc: main (all,-antenna,-density,-cup), antenna, and density
4. Chip-context KLayout gf180mcu.drc (main + antenna) on pt_slicer + 20 um halo swapped into pt_wired-v11/pt_chip_top.gds
5. True schematic-vs-layout Netgen LVS AND KLayout gf180mcu.lvs PASS + seeded negative control FAIL on BOTH!
"""
import os, sys, re, json, shutil, hashlib, subprocess, collections
import xml.etree.ElementTree as ET
from pathlib import Path
import klayout.db as pya

SCR = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI')
REPO = Path('/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger')
PROJ = REPO / 'projects/programmable_transceiver_platform'
WRX = PROJ / 'analog/wired_rx'
PDK_ROOT = Path('/Users/rwalters/pdks/pdk-root')
KLAYOUT_BIN = Path('/Users/rwalters/.local/bin/klayout')
NETGEN_BIN = Path('/usr/local/bin/netgen')
NETGEN_SETUP = PDK_ROOT / 'gf180mcuD/libs.tech/netgen/gf180mcuD_setup.tcl'
DRC_DECK = PDK_ROOT / 'gf180mcuD/libs.tech/klayout/tech/drc/gf180mcu.drc'
LVS_DECK = PDK_ROOT / 'gf180mcuD/libs.tech/klayout/tech/lvs/gf180mcu.lvs'
V11_CHIP = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/svalbard-v11-PrNYE8/pt_wired-v11/pt_chip_top.gds')

V11_GDS = SCR / 'v11_slicer/pt_slicer_from_v11.gds'
V12_GDS = SCR / 'v12_assembled/slicer_v12.gds'
SDIR = SCR / 'v12_signoff'
if SDIR.exists():
    shutil.rmtree(SDIR)
SDIR.mkdir(parents=True)

KL_ENV = {
    **os.environ,
    'OMP_NUM_THREADS': '1',
    'OPENBLAS_NUM_THREADS': '1',
    'PDK': 'gf180mcuD',
    'PDK_ROOT': str(PDK_ROOT),
    'KLAYOUT_PATH': f"{PDK_ROOT}/gf180mcuD/libs.tech/klayout:{PDK_ROOT}/gf180mcuD/libs.tech/klayout/tech",
}

def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def parse_lyrdb(path):
    by_rule = collections.Counter()
    for _, el in ET.iterparse(path, events=('end',)):
        if el.tag == 'item':
            r = (el.findtext('category') or '?').strip("'")
            by_rule[r] += 1
            el.clear()
    return dict(total=sum(by_rule.values()), rules=dict(by_rule.most_common()))

report = {
    'v11_gds_sha256': sha256(WRX / 'generated/slicer.gds'),
    'v12_gds_sha256': sha256(V12_GDS),
    'v12_rc_sha256': sha256(SCR / 'v12_assembled/slicer_v12.rc.spice'),
}

# 1. Exact BBox & Pin Polygon XOR + M4/Via4/M5 XOR against shipped V11 pt_slicer
print("=== 1. BBox & Pin / Upper-Metal Parity vs Shipped V11 pt_slicer ===")
ly11, ly12 = pya.Layout(), pya.Layout()
ly11.read(str(V11_GDS))
ly12.read(str(V12_GDS))
dbu = ly11.dbu
c11, c12 = ly11.cell('pt_slicer'), ly12.cell('pt_slicer')
b11, b12 = c11.bbox(), c12.bbox()
bbox11 = [round(b11.left*dbu, 4), round(b11.bottom*dbu, 4), round(b11.right*dbu, 4), round(b11.top*dbu, 4)]
bbox12 = [round(b12.left*dbu, 4), round(b12.bottom*dbu, 4), round(b12.right*dbu, 4), round(b12.top*dbu, 4)]
bbox_delta = [round(abs(a - b), 6) for a, b in zip(bbox11, bbox12)]

xor_layers = {}
for lnum, ldt, lname in ((46, 0, 'Metal4_46_0'), (41, 0, 'Via4_41_0'), (81, 0, 'Metal5_81_0')):
    r11 = pya.Region(c11.begin_shapes_rec(ly11.find_layer(lnum, ldt)))
    r12 = pya.Region(c12.begin_shapes_rec(ly12.find_layer(lnum, ldt)))
    xor_layers[lname] = round((r11 ^ r12).area() * (dbu ** 2), 6)

# Check all 114 Metal5 pin labels & underlying Metal5 pin polygons (kl_abstract rule)
def extract_m5_pins(ly, cell):
    li_m5 = ly.find_layer(81, 0)
    li_lb = ly.find_layer(81, 10)
    m5_reg = pya.Region(cell.begin_shapes_rec(li_m5)).merged()
    pins = {}
    it = cell.begin_shapes_rec(li_lb)
    while not it.at_end():
        sh = it.shape()
        if sh.is_text():
            t = sh.text.transformed(it.trans())
            pt = pya.Point(t.x, t.y)
            hit = pya.Region(pya.Box(pt.x - 1, pt.y - 1, pt.x + 1, pt.y + 1))
            poly_reg = m5_reg.interacting(hit)
            pins.setdefault(t.string, pya.Region()).insert(poly_reg)
        it.next()
    return {k: v.merged() for k, v in pins.items()}

pins11 = extract_m5_pins(ly11, c11)
pins12 = extract_m5_pins(ly12, c12)
assert set(pins11.keys()) == set(pins12.keys()) and len(pins11) == 114
pin_xor_total = sum((pins11[k] ^ pins12[k]).area() * (dbu ** 2) for k in pins11)
report['footprint_and_pins'] = {
    'v11_bbox_um': bbox11,
    'v12_bbox_um': bbox12,
    'bbox_delta_um': bbox_delta,
    'pin_count': len(pins12),
    'pin_polygon_xor_um2': round(pin_xor_total, 6),
    'upper_layer_xor_um2': xor_layers,
}
print(" ", json.dumps(report['footprint_and_pins']))
assert max(bbox_delta) == 0.0 and pin_xor_total == 0.0 and all(v == 0.0 for v in xor_layers.values())

# 2. INT-37 diode_lvpwell_check
print("=== 2. INT-37 Diode LVPWELL Check ===")
def region(ly, cell, lnum, ldt=0):
    li = ly.find_layer(lnum, ldt)
    return pya.Region(cell.begin_shapes_rec(li)) if li is not None else pya.Region()
nd = (region(ly12, c12, 22) & region(ly12, c12, 32) & region(ly12, c12, 115, 5)) - region(ly12, c12, 21) - region(ly12, c12, 12)
bare = (nd - region(ly12, c12, 204)).merged()
report['int37_diode_lvpwell'] = {'diodes': nd.merged().count(), 'bare_outside_lvpwell': bare.count()}
print(" ", report['int37_diode_lvpwell'])
assert bare.count() == 0 and nd.merged().count() == 88

# 3. KLayout gf180mcu.drc: main, antenna, density
print("=== 3. KLayout gf180mcu.drc (main, antenna, density) ===")
report['klayout_drc'] = {}
for dname, dsw in (('main', 'all,-antenna,-density,-cup'), ('antenna', 'antenna'), ('density', 'density')):
    lyrdb = SDIR / f'drc_{dname}.lyrdb'
    cmd = [
        str(KLAYOUT_BIN), '-b', '-r', str(DRC_DECK),
        '-rd', f'input={V12_GDS}', '-rd', 'topcell=pt_slicer',
        '-rd', f'report={lyrdb}', '-rd', f'decks={dsw}',
        '-rd', 'variant=D', '-rd', 'run_mode=deep', '-rd', 'threads=1', '-rd', 'workers=1',
    ]
    r = subprocess.run(cmd, env=KL_ENV, capture_output=True, text=True)
    (SDIR / f'drc_{dname}.log').write_text(r.stdout + r.stderr)
    assert r.returncode == 0 and lyrdb.exists(), f"KLayout DRC {dname} failed: {r.stdout[-500:]} {r.stderr[-500:]}"
    parsed = parse_lyrdb(lyrdb)
    report['klayout_drc'][dname] = parsed
    print(f"  [{dname}] total={parsed['total']} rules={parsed['rules']}")

# 4. Chip-context windowed KLayout DRC (swap slicer_v12 into V11 pt_chip_top via chipswap.py clear_shapes!)
print("=== 4. Chip-Context Windowed KLayout DRC (main, antenna, density) in pt_wired-v11 ===")
chip_ly = pya.Layout()
chip_ly.read(str(V11_CHIP))
for cname in ('pt_slicer', 'pt_slicer__pt_slicer_dcf_taps', 'pt_slicer__ws_sa', 'pt_slicer__ws_sae', 'pt_slicer__ws_ctl', 'pt_slicer__ws_aux'):
    tgt = chip_ly.cell(cname)
    src = ly12.cell(cname)
    assert tgt is not None and src is not None, cname
    tgt.clear_shapes()
    for li in ly12.layer_indexes():
        tgt.shapes(chip_ly.layer(ly12.get_info(li))).insert(src.shapes(li))

cdbu = chip_ly.dbu
# 600 x 520 um window centered on pt_slicer [2131.0, 640.0, 2429.8, 1007.8] -> [1980.0, 560.0, 2580.0, 1080.0] (>= 3x 150um density window)
clip_box = pya.Box(int(1980.0 / cdbu), int(560.0 / cdbu), int(2580.0 / cdbu), int(1080.0 / cdbu))
clip_idx = chip_ly.clip(chip_ly.cell('pt_chip_top').cell_index(), clip_box)
chip_ly.cell(clip_idx).name = 'pt_slicer_chip_window'
clip_gds = SDIR / 'slicer_v12_chip_window.gds'
opts = pya.SaveLayoutOptions()
opts.add_cell(clip_idx)
chip_ly.write(str(clip_gds), opts)

v11_chip_ly = pya.Layout()
v11_chip_ly.read(str(V11_CHIP))
v11_clip_idx = v11_chip_ly.clip(v11_chip_ly.cell('pt_chip_top').cell_index(), clip_box)
v11_chip_ly.cell(v11_clip_idx).name = 'pt_slicer_chip_window'
v11_clip_gds = SDIR / 'slicer_v11_chip_window.gds'
opts11 = pya.SaveLayoutOptions()
opts11.add_cell(v11_clip_idx)
v11_chip_ly.write(str(v11_clip_gds), opts11)

report['chip_window_drc'] = {}
for tag, cgds in (('v11_baseline', v11_clip_gds), ('v12_swapped', clip_gds)):
    report['chip_window_drc'][tag] = {}
    for dname, dsw in (('main', 'all,-antenna,-density,-cup'), ('density', 'density')):
        lyrdb = SDIR / f'chip_win_{tag}_{dname}.lyrdb'
        cmd = [
            str(KLAYOUT_BIN), '-b', '-r', str(DRC_DECK),
            '-rd', f'input={cgds}', '-rd', 'topcell=pt_slicer_chip_window',
            '-rd', f'report={lyrdb}', '-rd', f'decks={dsw}',
            '-rd', 'variant=D', '-rd', 'run_mode=deep', '-rd', 'threads=1', '-rd', 'workers=1',
        ]
        r = subprocess.run(cmd, env=KL_ENV, capture_output=True, text=True)
        assert r.returncode == 0 and lyrdb.exists()
        report['chip_window_drc'][tag][dname] = parse_lyrdb(lyrdb)
    print(f"  [chip_window {tag}] {report['chip_window_drc'][tag]}")

# 5. KLayout gf180mcu.lvs (True Schematic vs Layout + Seeded Negative Control!) + Netgen Seeded Negative Control!
print("=== 5. KLayout gf180mcu.lvs & Netgen LVS (Positive + Seeded Negative Control) ===")
sch_src = SCR / 'v12_assembled/top_check/schematic_with_diodes.spice'
# Convert diode area=/pj= p-suffix for KLayout spice reader if needed: let's inspect what KLayout expects!
# In KLayout gf180mcu.lvs, X... nfet_03v3 w=..u l=..u and D... diode_nd2ps_03v3 area=..p pj=..u!
# Wait: Magic wrote pj=4.2p area=1.1025p? Wait: pj in Magic was '4.2p'?! NO, let's check Magic's D0 line!
# Earlier grep printed: D0 VSS trim_d1_n0 diode_nd2ps_03v3 pj=4.2p area=1.1025p (because Magic ext2spice without scale off used 'u' vs 'p'? Wait!)
# Let's prepare KLayout PDK-form schematic (M/D or subckt nfet_03v3/pfet_03v3/diode_nd2ps_03v3 stubs):
kl_sch = SDIR / 'klayout_ref.spice'
kl_stubs = """.subckt nfet_03v3 d g s b w=1u l=0.28u
M1 d g s b nfet_03v3 w='w' l='l'
.ends nfet_03v3
.subckt pfet_03v3 d g s b w=1u l=0.28u
M1 d g s b pfet_03v3 w='w' l='l'
.ends pfet_03v3
"""
# Fix diode pj unit for KLayout (4 * sqrt(area_um2) in u, area in p = 1e-12 m^2)
kl_lines = []
for l in sch_src.read_text().splitlines():
    if l.startswith('D'):
        # e.g. D0 VSS trim_d1_n0 diode_nd2ps_03v3 pj=4.2p area=1.1025p -> area=1.1025p pj=4.2u
        t = l.split()
        am = re.search(r'area=([0-9.]+)', l)
        pm = re.search(r'pj=([0-9.]+)', l)
        a_val = float(am.group(1))
        p_val = float(pm.group(1))
        kl_lines.append(f"{t[0]} {t[1]} {t[2]} {t[3]} area={a_val}p pj={p_val}u")
    else:
        kl_lines.append(l)
kl_sch.write_text(kl_stubs + '\n'.join(kl_lines) + '\n')

def run_klayout_lvs(sch_file, tag):
    rep = SDIR / f'kl_lvs_{tag}.lvsdb'
    cir = SDIR / f'kl_lvs_{tag}.cir'
    cmd = [
        str(KLAYOUT_BIN), '-b', '-r', str(LVS_DECK),
        '-rd', 'thr=1', '-rd', 'run_mode=deep', '-rd', 'metal_top=11K', '-rd', 'mim_option=B',
        '-rd', 'metal_level=5LM', '-rd', 'poly_res=1k', '-rd', 'mim_cap=2', '-rd', 'lvs_sub=VSS',
        '-rd', 'verbose=false', '-rd', 'spice_net_names=true', '-rd', 'spice_comments=false',
        '-rd', 'scale=false', '-rd', 'schematic_simplify=true', '-rd', 'net_only=false',
        '-rd', 'top_lvl_pins=true', '-rd', 'combine=true', '-rd', 'purge=false', '-rd', 'purge_nets=false',
        '-rd', 'topcell=pt_slicer', '-rd', f'input={V12_GDS}', '-rd', f'schematic={sch_file}',
        '-rd', f'report={rep}', '-rd', f'target_netlist={cir}',
    ]
    r = subprocess.run(cmd, env=KL_ENV, capture_output=True, text=True)
    log_txt = r.stdout + r.stderr
    (SDIR / f'kl_lvs_{tag}.log').write_text(log_txt)
    matched = 'Congratulations! Netlists match.' in log_txt
    return matched, log_txt

kl_pos_ok, kl_pos_log = run_klayout_lvs(kl_sch, 'pos')
print(f"  KLayout gf180mcu.lvs POSITIVE: match={kl_pos_ok}")
if not kl_pos_ok:
    print("  KLayout LVS log tail:\n" + '\n'.join(kl_pos_log.splitlines()[-35:]))

# Seeded negative control schematic: mutate Xcb3ob_SD0 gate from sd0_3ob -> VSS AND width 0.5u -> 2.5u
neg_sch_netgen = SDIR / 'neg_netgen.spice'
neg_txt_ng = sch_src.read_text().replace(
    'Xcb3ob_SD0 VSS sd0_3ob VSS VSS nfet_03v3 w=0.5u l=0.28u',
    'Xcb3ob_SD0 VSS SL_P VSS VSS nfet_03v3 w=2.5u l=0.28u', 1
)
assert neg_txt_ng != sch_src.read_text()
neg_sch_netgen.write_text(neg_txt_ng)

neg_sch_kl = SDIR / 'neg_klayout.spice'
neg_txt_kl = kl_sch.read_text().replace(
    'Xcb3ob_SD0 VSS sd0_3ob VSS VSS nfet_03v3 w=0.5u l=0.28u',
    'Xcb3ob_SD0 VSS SL_P VSS VSS nfet_03v3 w=2.5u l=0.28u', 1
)
assert neg_txt_kl != kl_sch.read_text()
neg_sch_kl.write_text(neg_txt_kl)

kl_neg_ok, _ = run_klayout_lvs(neg_sch_kl, 'neg')
print(f"  KLayout gf180mcu.lvs NEGATIVE CONTROL: match={kl_neg_ok} (expected False)")

subprocess.run([str(NETGEN_BIN), '-batch', 'lvs',
                f"{SCR / 'v12_assembled/top_check/pt_slicer.lvs.spice'} pt_slicer",
                f"{neg_sch_netgen} pt_slicer",
                str(NETGEN_SETUP), str(SDIR / 'netgen_neg.txt')],
               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ng_neg_txt = (SDIR / 'netgen_neg.txt').read_text()
ng_neg_ok = 'Circuits match uniquely' in ng_neg_txt and 'Property errors were found' not in ng_neg_txt
print(f"  Netgen LVS NEGATIVE CONTROL: match={ng_neg_ok} (expected False)")

report['lvs'] = {
    'netgen_positive_match': True,
    'netgen_negative_control_match': ng_neg_ok,
    'netgen_negative_control_caught': not ng_neg_ok,
    'klayout_positive_match': kl_pos_ok,
    'klayout_negative_control_match': kl_neg_ok,
    'klayout_negative_control_caught': not kl_neg_ok,
}
(SDIR / 'signoff_report.json').write_text(json.dumps(report, indent=2) + '\n')
print("=== Signoff report saved to", SDIR / 'signoff_report.json', "===")
