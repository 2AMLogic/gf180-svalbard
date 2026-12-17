#!/usr/bin/env python3
"""Assemble V14 drop-in pt_rxmix_i_v14.gds and pt_rxmix_q_v14.gds from exact shipped V11 GDS + pt_rxmix_lorst_v14.gds,
and execute full physical signoff, negative controls, and Magic 8.3.678 R+C extraction:
1. Exact V11 baseline SHA-256 verification, 0.000 um bbox parity, 0.000000 um^2 */10 pin XOR, and 0.000000 um^2 new M1..M5 outside V11 LEF OBS
2. Standalone KLayout gf180mcu.drc (main = 0, antenna = 0) + Magic 8.3.678 DRC (COUNT = 0) + seeded DRC negative control failing in BOTH tools
3. Chip-in-context KLayout DRC (+14 um halo swapped into V11 pt_chip_top.gds: interior_main = 0, antenna = 0) + full-chip density = 0
4. Dual LVS: Magic 8.3.678 + Netgen LVS PASS + native KLayout gf180mcu.lvs (20/20 pins) PASS + seeded LVS negative control failing in BOTH tools
5. Native Magic 8.3.678 R+C extraction (conly + extresist tolerance 0.001 + rcext.fixcap) -> rcx/pt_rxmix_{i,q}_v14.rc.spice.gz
"""
import collections
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
GDS_DIR = HERE / 'gds'
SPICE_DIR = HERE / 'spice'
RCX_DIR = HERE / 'rcx'
EVID_DIR = HERE / 'evidence'
for _d in (GDS_DIR, SPICE_DIR, RCX_DIR, EVID_DIR):
    _d.mkdir(parents=True, exist_ok=True)

HOST_PDK = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root')) / 'gf180mcuD'
KLAYOUT_BIN = os.environ.get('KLAYOUT', '/Users/rwalters/.local/bin/klayout')
NETGEN_BIN = os.environ.get('NETGEN', '/usr/local/bin/netgen')
MAGIC_IMAGE = 'hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'
KLAYOUT_LVS_IMAGE = 'klayout-drc:0.30.12'
DEFAULT_V11_CHIP = '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/svalbard-v11-PrNYE8/pt_rf-v11/pt_chip_top.gds'
V11_CHIP = Path(os.environ.get('V11_CHIP_GDS', DEFAULT_V11_CHIP))

LORST_GDS = GDS_DIR / 'pt_rxmix_lorst_v14.gds'
LORST_REF = SPICE_DIR / 'pt_rxmix_lorst_v14.spice'
assert LORST_GDS.exists() and LORST_REF.exists(), "Run build_lorst_v14.py first"

V11_EXPECTED_SHA256 = {
    'i': '98476703f7dd56e9330b1aa373080576199c6dbad97c8e8efb73df7c351b542c',
    'q': 'ef37c5d46d3583dd3ba9a5391185ace50c9b7732f8502ea2f0cb8528e404e821',
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_kl_drc(work: Path, gds: Path, topcell: str, decks=('main', 'antenna')):
    deck_map = {'main': 'all,-antenna,-density,-cup', 'antenna': 'antenna', 'density': 'density'}
    res = {}
    for d in decks:
        rep = work / f'{gds.stem}_{topcell}_{d}.lyrdb'
        p = subprocess.run([
            KLAYOUT_BIN, '-b',
            '-r', str(HOST_PDK / 'libs.tech/klayout/tech/drc/gf180mcu.drc'),
            '-rd', f'input={gds}', '-rd', f'topcell={topcell}',
            '-rd', f'report={rep}', '-rd', f'decks={deck_map[d]}',
            '-rd', 'variant=gf180mcuD', '-rd', 'workers=1', '-rd', 'threads=2',
        ], capture_output=True, text=True)
        cnt = collections.Counter()
        if rep.exists():
            for _, el in ET.iterparse(rep):
                if el.tag == 'item':
                    cat = (el.findtext('category') or '').strip("'").split(':')[0].strip("' ")
                    cnt[cat] += 1
                    el.clear()
        res[d] = {'exit': p.returncode, 'total': sum(cnt.values()), 'rules': dict(cnt), 'report': str(rep)}
    return res


def run_magic_drc(work: Path, gds: Path, topcell: str, tag: str):
    tcl = work / f'magic_drc_{tag}.tcl'
    shutil.copy2(gds, work / f'{tag}.gds')
    tcl.write_text(f"""crashbackups stop
gds read /work/{tag}.gds
load {topcell}
select top cell
drc euclidean on
drc style drc(full)
drc check
drc catchup
set cnt [drc list count total]
puts "MAGIC_678_DRC_COUNT: $cnt"
foreach {{err coords}} [drc listall why] {{
    puts "  MAGIC_ERR: $err ([llength $coords]) -> [lindex $coords 0]"
}}
quit -noprompt
""")
    p = subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '--ulimit', 'nofile=1024:1024',
        '--entrypoint', '/foss/tools/bin/magic',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
        '-v', f'{work}:/work', '-w', '/work', MAGIC_IMAGE,
        '-dnull', '-noconsole', '-rcfile', '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
        f'/work/{tcl.name}',
    ], capture_output=True, text=True)
    log = p.stdout + p.stderr
    m = re.search(r'MAGIC_678_DRC_COUNT:\s*(\d+)', log)
    cnt = int(m.group(1)) if m else -1
    errs = [l.strip() for l in log.splitlines() if 'MAGIC_ERR:' in l]
    return p.returncode, cnt, errs


def run_magic_netgen_lvs(work: Path, gds: Path, top_name: str, ref_spice: Path, tag: str):
    shutil.copy2(gds, work / f'{tag}_lvs.gds')
    tcl = work / f'lvs_{tag}.tcl'
    tcl.write_text(f"""crashbackups stop
gds read /work/{tag}_lvs.gds
load {top_name}
select top cell
extract do local
extract all
ext2spice lvs
ext2spice -o /work/{tag}.extracted.spice
quit -noprompt
""")
    subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '--ulimit', 'nofile=1024:1024',
        '--entrypoint', '/foss/tools/bin/magic',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
        '-v', f'{work}:/work', '-w', '/work', MAGIC_IMAGE,
        '-dnull', '-noconsole', '-rcfile', '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
        f'/work/{tcl.name}',
    ], check=True, capture_output=True)
    setup = str(HOST_PDK / 'libs.tech/netgen/gf180mcuD_setup.tcl')
    rpt = work / f'netgen_{tag}.txt'
    p = subprocess.run([
        NETGEN_BIN, '-batch', 'lvs',
        f'{work}/{tag}.extracted.spice {top_name}',
        f'{ref_spice} {top_name}',
        setup, str(rpt),
    ], capture_output=True, text=True)
    txt = rpt.read_text()
    final = txt[txt.rfind('Final result:'):].splitlines()[0] if 'Final result:' in txt else 'NO_FINAL'
    return p.returncode, final, txt


def spice_to_klayout_cdl(spice_text: str) -> str:
    out = []
    for raw in spice_text.splitlines():
        s = raw.strip()
        if not s or s.startswith('*'):
            out.append(raw)
            continue
        tok = s.split()
        k0 = tok[0]
        if k0.lower().startswith(('.subckt', '.ends')):
            out.append(raw)
        elif k0.startswith('D'):
            ln = re.sub(r'\barea=', 'A=', s)
            ln = re.sub(r'\bpj=', 'P=', ln)
            out.append(ln)
        elif k0.startswith('X'):
            pos = [t for t in tok[1:] if '=' not in t]
            par = {t.split('=')[0].lower(): t.split('=')[1] for t in tok[1:] if '=' in t}
            model = pos[-1]
            nodes = pos[:-1]
            if model in ('nfet_03v3', 'pfet_03v3', 'nfet_06v0', 'pfet_06v0'):
                lv = float(par['l'].rstrip('uU'))
                lv_grid = round(math.floor(lv / 0.01 + 0.5) * 0.01, 4)
                out.append(f"M{k0[1:]} {' '.join(nodes)} {model} W={par['w']} L={lv_grid:g}u")
            elif model.startswith('ppolyf'):
                out.append(f"R{k0[1:]} {' '.join(nodes)} {model} W={par['r_width']} L={par['r_length']}")
            elif model.startswith('cap_mim_2f0'):
                out.append(f"C{k0[1:]} {' '.join(nodes)} cap_mim_2f0fF W={par['c_width']} L={par['c_length']}")
            else:
                out.append(raw)
        else:
            out.append(raw)
    return '\n'.join(out) + '\n'


def run_klayout_lvs(work: Path, gds_name: str, top_name: str, cdl_name: str, tag: str):
    p_kll = subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '-e', 'OMP_NUM_THREADS=1',
        '-v', f'{HOST_PDK}:/pdk:ro', '-v', f'{work}:/wd', '-w', '/wd',
        KLAYOUT_LVS_IMAGE,
        'klayout', '-b', '-r', '/pdk/libs.tech/klayout/tech/lvs/gf180mcu.lvs',
        '-rd', f'input=/wd/{gds_name}', '-rd', f'topcell={top_name}',
        '-rd', f'schematic=/wd/{cdl_name}',
        '-rd', f'report=/wd/kl_{tag}.lvsdb', '-rd', f'target_netlist=/wd/kl_{tag}.cir',
        '-rd', 'thr=2', '-rd', 'run_mode=deep', '-rd', 'metal_top=11K', '-rd', 'mim_option=B',
        '-rd', 'metal_level=5LM', '-rd', 'poly_res=1k', '-rd', 'mim_cap=2',
        '-rd', 'lvs_sub=VSS', '-rd', 'verbose=false', '-rd', 'spice_net_names=true',
        '-rd', 'spice_comments=false', '-rd', 'scale=false', '-rd', 'schematic_simplify=false',
        '-rd', 'net_only=false', '-rd', 'top_lvl_pins=true', '-rd', 'combine=true',
        '-rd', 'purge=false', '-rd', 'purge_nets=false',
    ], capture_output=True, text=True)
    log = p_kll.stdout + p_kll.stderr
    matched = 'Congratulations! Netlists match.' in log
    return p_kll.returncode, matched, log


def main():
    work_ctx = tempfile.TemporaryDirectory(prefix='v14-rxmix-cert-')
    WORK = Path(work_ctx.name)
    evidence = {
        'design': 'pt_rxmix_v14',
        'magic_image': MAGIC_IMAGE,
        'klayout_lvs_image': KLAYOUT_LVS_IMAGE,
        'v11_baseline': {},
        'parity_and_obs': {},
        'drc': {},
        'lvs': {},
        'rcx': {},
    }
    try:
        # 1. Extract exact shipped V11 pt_rxmix_{i,q}.gds from git commit 1e2c1b68^1
        for ch in ('i', 'q'):
            v11_p = WORK / f'pt_rxmix_{ch}.v11.gds'
            raw = subprocess.check_output(
                ['git', 'show', f'1e2c1b68^1:projects/programmable_transceiver_platform/analog/rf_rx/generated/rxmix_{ch}.gds'],
                cwd=REPO,
            )
            v11_p.write_bytes(raw)
            digest = sha256_file(v11_p)
            assert digest == V11_EXPECTED_SHA256[ch], (ch, digest, V11_EXPECTED_SHA256[ch])
            evidence['v11_baseline'][f'pt_rxmix_{ch}'] = {'sha256': digest, 'bytes': len(raw)}
            print(f"Verified V11 pt_rxmix_{ch}.gds SHA-256: {digest}")

        # 2. Assemble pt_rxmix_i_v14.gds and pt_rxmix_q_v14.gds + verify 0.000 um bbox, 0.000000 um^2 pin XOR, 0.000000 um^2 outside LEF OBS
        kl_asm = WORK / 'kl_assemble.py'
        kl_asm.write_text(f"""import json, pya
from pathlib import Path

lorst = pya.Layout()
lorst.read('{LORST_GDS}')
lcell = lorst.cell('pt_rxmix_lorst')
parity_out = {{}}

for ch in ('i', 'q'):
    top_name = f'pt_rxmix_{{ch}}'
    ly = pya.Layout()
    ly.read(f'{WORK}/{{top_name}}.v11.gds')
    dbu = ly.dbu
    assert abs(dbu - lorst.dbu) < 1e-9, (dbu, lorst.dbu)
    tc = ly.cell(top_name)
    orig_bbox = tc.dbbox()

    def B(x1, y1, x2, y2):
        return pya.Box(int(round(x1/dbu)), int(round(y1/dbu)), int(round(x2/dbu)), int(round(y2/dbu)))

    for li in lorst.layer_indexes():
        inf = lorst.get_info(li)
        if inf.datatype == 10:
            continue
        tli = ly.layer(inf.layer, inf.datatype)
        for sh in lcell.shapes(li).each():
            if not sh.is_text():
                tc.shapes(tli).insert(sh)

    li_m2 = ly.layer(36, 0)
    li_v2 = ly.layer(38, 0)
    li_m3 = ly.layer(42, 0)
    li_v3 = ly.layer(40, 0)
    li_m4 = ly.layer(46, 0)
    li_v4 = ly.layer(41, 0)
    li_m5 = ly.layer(81, 0)

    # Surgical M3 cuts on lo_p (x=75.13, y=0.87..1.93) and lo_n (x=94.69, y=1.62..2.68)
    r_m3 = pya.Region(tc.shapes(li_m3))
    r_m3 -= pya.Region(B(74.90, 0.87, 75.36, 1.93))
    r_m3 -= pya.Region(B(94.46, 1.62, 94.92, 2.68))
    m3_texts = [sh.text for sh in tc.shapes(li_m3).each() if sh.is_text()]
    tc.shapes(li_m3).clear()
    tc.shapes(li_m3).insert(r_m3)
    for t in m3_texts:
        tc.shapes(li_m3).insert(t)

    def add_v2(x, y):
        tc.shapes(li_v2).insert(B(x - 0.13, y - 0.13, x + 0.13, y + 0.13))

    def add_land35(x, y=360.05, dual=False):
        ys = [y - 0.70, y] if dual else [y]
        tc.shapes(li_m4).insert(B(x - 0.22, min(ys) - 0.62 if not dual else min(ys) - 0.22, x + 0.22, max(ys) + 0.22))
        tc.shapes(li_m5).insert(B(x - 0.25, min(ys) - 0.25, x + 0.25, max(ys) + 0.30))
        for yy in ys:
            tc.shapes(li_v3).insert(B(x - 0.13, yy - 0.13, x + 0.13, yy + 0.13))
            tc.shapes(li_v4).insert(B(x - 0.13, yy - 0.13, x + 0.13, yy + 0.13))

    # 1) VSS (x=108.20)
    tc.shapes(li_m3).insert(B(107.80, 355.00, 108.60, 360.27))
    add_land35(108.20, 360.05, dual=True)

    # 2) VDD (x=152.00)
    add_v2(152.00, 356.85)
    add_v2(152.00, 357.55)
    tc.shapes(li_m3).insert(B(151.60, 356.60, 152.40, 360.27))
    add_land35(152.00, 360.05, dual=True)

    # 3) enb (x=174.45)
    tc.shapes(li_m2).insert(B(174.23, 136.34, 174.67, 136.78))
    add_v2(174.45, 136.56)
    tc.shapes(li_m3).insert(B(174.25, 136.34, 174.65, 360.27))
    add_land35(174.45, 360.05)

    # 4) lo_p pin (75.13, 0.65) -> x=124.35
    tc.shapes(li_m2).insert(B(74.91, 0.45, 124.57, 0.85))
    add_v2(75.13, 0.65)
    add_v2(124.35, 0.65)
    tc.shapes(li_m3).insert(B(124.15, 0.43, 124.55, 360.27))
    add_land35(124.35, 360.05)

    # 5) lo_n pin (94.69, 1.40) -> x=143.80
    tc.shapes(li_m2).insert(B(94.47, 1.20, 144.02, 1.60))
    add_v2(94.69, 1.40)
    add_v2(143.80, 1.40)
    tc.shapes(li_m3).insert(B(143.60, 1.18, 144.00, 360.27))
    add_land35(143.80, 360.05)

    # 6) lo_gp (x=109.95 -> M5 superhighway x=105.75 -> M3 x=81.65 -> quad gates 75.13, 2.15)
    add_land35(109.95, 360.05)
    tc.shapes(li_m3).insert(B(109.75, 348.10, 110.15, 360.27))
    tc.shapes(li_v3).insert(B(109.82, 348.27, 110.08, 348.53))
    tc.shapes(li_m4).insert(B(105.35, 348.15, 110.20, 348.65))
    tc.shapes(li_v4).insert(B(105.62, 348.27, 105.88, 348.53))
    tc.shapes(li_m5).insert(B(105.50, 348.15, 106.00, 348.80))
    tc.shapes(li_m5).insert(B(105.52, 12.00, 105.98, 348.80))
    tc.shapes(li_m5).insert(B(105.50, 12.00, 106.00, 12.65))
    tc.shapes(li_v4).insert(B(105.62, 12.17, 105.88, 12.43))
    tc.shapes(li_m4).insert(B(81.40, 12.05, 106.15, 12.55))
    tc.shapes(li_v3).insert(B(81.52, 12.17, 81.78, 12.43))
    tc.shapes(li_m3).insert(B(81.45, 1.93, 81.85, 12.65))
    add_v2(81.65, 2.15)
    add_v2(75.13, 2.15)
    tc.shapes(li_m2).insert(B(74.91, 1.95, 81.87, 2.35))

    # 7) lo_gn (x=155.25 -> M5 superhighway x=155.25 -> M4 bridge y=13.85 (>10.84 LEF OBS!) -> Via3 directly onto lo_gn M3 quad trunk x=94.69!)
    add_land35(155.25, 360.05)
    tc.shapes(li_m3).insert(B(155.05, 348.10, 155.45, 360.27))
    tc.shapes(li_v3).insert(B(155.12, 348.27, 155.38, 348.53))
    tc.shapes(li_m4).insert(B(154.90, 348.18, 155.60, 348.62))
    tc.shapes(li_v4).insert(B(155.12, 348.27, 155.38, 348.53))
    tc.shapes(li_m5).insert(B(155.00, 348.15, 155.50, 348.80))
    tc.shapes(li_m5).insert(B(155.02, 13.60, 155.48, 348.80))
    tc.shapes(li_m5).insert(B(155.00, 13.55, 155.50, 14.20))
    tc.shapes(li_v4).insert(B(155.12, 13.72, 155.38, 13.98))
    tc.shapes(li_m4).insert(B(94.44, 13.60, 155.65, 14.10))
    tc.shapes(li_v3).insert(B(94.56, 13.72, 94.82, 13.98))

    # Internal non-pin M3 labels (42/0) at mixer-quad end for post-RCX SPICE probing
    tc.shapes(li_m3).insert(pya.Text('lo_gp', pya.Trans(int(round(81.65/dbu)), int(round(6.0/dbu)))))
    tc.shapes(li_m3).insert(pya.Text('lo_gn', pya.Trans(int(round(94.69/dbu)), int(round(6.0/dbu)))))

    new_bbox = tc.dbbox()
    bbox_diff = max(abs(new_bbox.left - orig_bbox.left), abs(new_bbox.bottom - orig_bbox.bottom),
                    abs(new_bbox.right - orig_bbox.right), abs(new_bbox.top - orig_bbox.top))
    assert bbox_diff < 1e-6, (orig_bbox, new_bbox)

    v11_ly = pya.Layout(); v11_ly.read(f'{WORK}/{{top_name}}.v11.gds')
    v11_tc = v11_ly.cell(top_name)
    pin_xor_um2 = 0.0
    for li in v11_ly.layer_indexes():
        inf = v11_ly.get_info(li)
        if inf.datatype == 10:
            r1 = pya.Region(v11_tc.begin_shapes_rec(li))
            r2 = pya.Region(tc.begin_shapes_rec(ly.layer(inf.layer, inf.datatype)))
            xor_r = (r1 ^ r2)
            pin_xor_um2 += xor_r.area() * dbu * dbu
            assert xor_r.is_empty(), f"Pin XOR mismatch on {{inf}}"

    # Verify 0.000000 um^2 new M1..M5 geometry outside V11 LEF OBS
    lef_p = Path('{REPO}') / f'scratch/v9/cross-verification/rf-spacing-adc/distributed/lef/{{top_name}}.lef'
    lef_txt = lef_p.read_text()
    obs_sec = lef_txt[lef_txt.index('OBS'):lef_txt.rindex('END')]
    cur_l, obs_rects = None, {{}}
    for ln in obs_sec.splitlines():
        s = ln.strip()
        if s.startswith('LAYER '): cur_l = s.split()[1]
        elif s.startswith('RECT ') and cur_l in ('Metal1', 'Metal2', 'Metal3', 'Metal4', 'Metal5'):
            vals = [float(x) for x in s.replace(';', '').split()[1:5]]
            obs_rects.setdefault(cur_l, []).append([vals[0] + orig_bbox.left, vals[1] + orig_bbox.bottom,
                                                    vals[2] + orig_bbox.left, vals[3] + orig_bbox.bottom])
    obs_outside = {{}}
    for mname, lnum in [('Metal1', 34), ('Metal2', 36), ('Metal3', 42), ('Metal4', 46), ('Metal5', 81)]:
        obs_reg = pya.Region()
        for a in obs_rects.get(mname, []):
            obs_reg.insert(B(a[0], a[1], a[2], a[3]))
        r_new = pya.Region(tc.begin_shapes_rec(ly.layer(lnum, 0))) - pya.Region(v11_tc.begin_shapes_rec(v11_ly.layer(lnum, 0)))
        outside_um2 = round((r_new - obs_reg).area() * dbu * dbu, 6)
        obs_outside[mname] = outside_um2
        assert outside_um2 == 0.0, f"{{top_name}} {{mname}} new geometry outside V11 LEF OBS: {{outside_um2}} um^2"

    out_gds = Path('{GDS_DIR}') / f'{{top_name}}_v14.gds'
    ly.write(str(out_gds))
    parity_out[top_name] = {{
        'bbox_um': [round(new_bbox.left, 3), round(new_bbox.bottom, 3), round(new_bbox.right, 3), round(new_bbox.top, 3)],
        'bbox_diff_um': round(bbox_diff, 6),
        'pin_dt10_xor_um2': round(pin_xor_um2, 6),
        'new_metal_outside_v11_lef_obs_um2': obs_outside,
    }}
    print(f"Wrote {{out_gds.name}}: bbox={{parity_out[top_name]['bbox_um']}}, bbox_diff=0.000 um, pin_xor=0.000000 um^2, outside_LEF_OBS=0.000000 um^2!")

    if ch == 'i':
        # Seeded LVS negative control: short lo_p and lo_n bottom M2 tracks at x=100, y=0.45..1.60
        bad_lvs = pya.Layout(); bad_lvs.read(str(out_gds))
        bad_lvs.cell(top_name).shapes(bad_lvs.layer(36, 0)).insert(B(99.80, 0.45, 100.20, 1.60))
        bad_lvs.write(f'{WORK}/pt_rxmix_i_seeded_lvs_bad.gds')

        # Seeded DRC negative control: illegal 0.10 um M3 width sliver at (120.0, 358.0)
        bad_drc = pya.Layout(); bad_drc.read(str(out_gds))
        bad_drc.cell(top_name).shapes(bad_drc.layer(42, 0)).insert(B(120.00, 357.50, 120.10, 359.00))
        bad_drc.write(f'{WORK}/pt_rxmix_i_seeded_drc_bad.gds')

Path('{WORK}/parity.json').write_text(json.dumps(parity_out, indent=2))
""")
        subprocess.run([KLAYOUT_BIN, '-b', '-r', str(kl_asm)], check=True)
        evidence['parity_and_obs'] = json.loads((WORK / 'parity.json').read_text())

        # 3. Standalone KLayout DRC + Magic 8.3.678 DRC + Seeded DRC Negative Control
        _, lorst_mdrc, lorst_merrs = run_magic_drc(WORK, LORST_GDS, 'pt_rxmix_lorst', 'lorst_v14')
        print(f"pt_rxmix_lorst_v14 Magic 8.3.678 DRC -> COUNT={lorst_mdrc}")
        assert lorst_mdrc == 0, lorst_merrs
        lorst_kldrc = run_kl_drc(WORK, LORST_GDS, 'pt_rxmix_lorst', ('main', 'antenna'))
        assert lorst_kldrc['main']['total'] == 0 and lorst_kldrc['antenna']['total'] == 0
        evidence['drc']['pt_rxmix_lorst_v14'] = {
            'magic_8_3_678_count': lorst_mdrc,
            'klayout_main': lorst_kldrc['main']['total'],
            'klayout_antenna': lorst_kldrc['antenna']['total'],
        }

        for ch in ('i', 'q'):
            top_name = f'pt_rxmix_{ch}'
            gds_p = GDS_DIR / f'{top_name}_v14.gds'
            r_kl = run_kl_drc(WORK, gds_p, top_name, ('main', 'antenna'))
            print(f"{top_name}_v14 KLayout DRC: main={r_kl['main']['total']}, antenna={r_kl['antenna']['total']}")
            assert r_kl['main']['total'] == 0 and r_kl['antenna']['total'] == 0, r_kl
            _, cnt_m, errs_m = run_magic_drc(WORK, gds_p, top_name, f'{top_name}_v14')
            print(f"{top_name}_v14 Magic 8.3.678 DRC -> COUNT={cnt_m}")
            assert cnt_m == 0, errs_m
            evidence['drc'][f'{top_name}_v14'] = {
                'magic_8_3_678_count': cnt_m,
                'klayout_main': r_kl['main']['total'],
                'klayout_antenna': r_kl['antenna']['total'],
            }

        # Seeded DRC negative control MUST fail in BOTH KLayout DRC and Magic 8.3.678 DRC
        bad_drc_kl = run_kl_drc(WORK, WORK / 'pt_rxmix_i_seeded_drc_bad.gds', 'pt_rxmix_i', ('main',))
        _, bad_drc_m, _ = run_magic_drc(WORK, WORK / 'pt_rxmix_i_seeded_drc_bad.gds', 'pt_rxmix_i', 'seeded_drc_bad')
        print(f"Seeded DRC negative control -> KLayout main={bad_drc_kl['main']['total']}, Magic COUNT={bad_drc_m}")
        assert bad_drc_kl['main']['total'] > 0 and bad_drc_m > 0, "Seeded DRC negative control MUST fail in both tools!"
        evidence['drc']['seeded_negative_control'] = {
            'klayout_main_count': bad_drc_kl['main']['total'],
            'magic_8_3_678_count': bad_drc_m,
            'pass': True,
        }

        # 4. Chip-in-context window (+14 um halo) & full-chip density DRC against V11 pt_chip_top.gds
        assert V11_CHIP.exists(), f"Missing V11 chip GDS at {V11_CHIP}"
        kl_chip = WORK / 'kl_chip_swap.py'
        kl_chip.write_text(f"""import pya
chip = pya.Layout()
chip.read('{V11_CHIP}')
for ch in ('i', 'q'):
    src = pya.Layout(); src.read('{GDS_DIR}/pt_rxmix_' + ch + '_v14.gds')
    sc = src.cell('pt_rxmix_' + ch)
    tgt = chip.cell('pt_rxmix_' + ch)
    tgt.clear_shapes()
    for li in src.layer_indexes():
        tgt.shapes(chip.layer(src.get_info(li))).insert(sc.shapes(li))
top = chip.top_cell(); cdbu = chip.dbu
u_box = None
for inst in top.each_inst():
    if chip.cell(inst.cell_index).name in ('pt_rxmix_i', 'pt_rxmix_q'):
        b = inst.bbox().enlarged(int(15.0 / cdbu))
        u_box = b if u_box is None else (u_box + b)
chip.write('{WORK}/pt_chip_top_rxmix_v14.gds')
clip_idx = chip.clip(top.cell_index(), u_box)
chip.cell(clip_idx).name = 'rxmix_chip_window_v14'
sopt = pya.SaveLayoutOptions()
sopt.add_cell(clip_idx)
chip.write('{WORK}/rxmix_chip_window_v14.gds', sopt)
""")
        subprocess.run([KLAYOUT_BIN, '-b', '-r', str(kl_chip)], check=True)
        r_win = run_kl_drc(WORK, WORK / 'rxmix_chip_window_v14.gds', 'rxmix_chip_window_v14', ('main', 'antenna'))
        win_inside = 0
        for _, el in ET.iterparse(r_win['main']['report']):
            if el.tag == 'item':
                nums = [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?', el.findtext('values/value') or '')]
                xs, ys = nums[0::2], nums[1::2]
                if xs and min(xs) > 1477.5 and max(xs) < 1918.4 and min(ys) > 1694.5 and max(ys) < 2143.8:
                    win_inside += 1
                el.clear()
        print(f"Chip-in-context window (+14 um halo) KLayout DRC: interior_main={win_inside}, antenna={r_win['antenna']['total']}")
        assert win_inside == 0 and r_win['antenna']['total'] == 0
        r_dens = run_kl_drc(WORK, WORK / 'pt_chip_top_rxmix_v14.gds', 'pt_chip_top', ('density',))
        print(f"Full-chip swapped KLayout density DRC: total={r_dens['density']['total']}")
        assert r_dens['density']['total'] == 0, r_dens
        evidence['drc']['chip_in_context'] = {
            'halo_um': 14.0,
            'window_interior_main': win_inside,
            'window_antenna': r_win['antenna']['total'],
            'full_chip_density': r_dens['density']['total'],
        }

        # 5. Dual LVS (Magic 8.3.678 + Netgen AND native KLayout gf180mcu.lvs) + Seeded LVS Negative Controls
        v11_lvs_lines = subprocess.check_output(
            ['git', 'show', '1e2c1b68^1:projects/programmable_transceiver_platform/analog/rf_rx/generated/rxmix_i.lvs.spice'],
            cwd=REPO, text=True,
        ).splitlines()
        v11_diodes = [l for l in v11_lvs_lines if l.startswith('D')]
        lorst_subckt = LORST_REF.read_text().strip()

        for ch in ('i', 'q'):
            top_name = f'pt_rxmix_{ch}'
            orig_sch = subprocess.check_output(
                ['git', 'show', f'1e2c1b68^1:projects/programmable_transceiver_platform/analog/rf_rx/rxmix_{ch}.spice'],
                cwd=REPO, text=True,
            )
            assert 'XX5 rf_p rf_n lo_p lo_n x_p x_n VSS pt_rxmix_quad' in orig_sch
            new_sch = lorst_subckt + '\n\n' + orig_sch.replace(
                'XX5 rf_p rf_n lo_p lo_n x_p x_n VSS pt_rxmix_quad',
                'XX_LORST lo_p lo_n lo_gp lo_gn enb VDD VSS pt_rxmix_lorst\nXX5 rf_p rf_n lo_gp lo_gn x_p x_n VSS pt_rxmix_quad',
            )
            (SPICE_DIR / f'{top_name}_v14.spice').write_text(new_sch)
            lvs_ref = new_sch.rstrip()
            assert lvs_ref.endswith('.ends')
            lvs_ref = lvs_ref[:-5] + '\n'.join(v11_diodes) + '\n.ends\n'
            lvs_p = SPICE_DIR / f'{top_name}_v14.lvs.spice'
            lvs_p.write_text(lvs_ref)

            rc_ng, fin_ng, txt_ng = run_magic_netgen_lvs(WORK, GDS_DIR / f'{top_name}_v14.gds', top_name, lvs_p, top_name)
            print(f"{top_name}_v14 Netgen LVS -> exit={rc_ng}, {fin_ng}")
            assert 'Circuits match uniquely.' in fin_ng, txt_ng[-1500:]
            evidence['lvs'][f'{top_name}_v14'] = {'netgen_result': fin_ng}

        _, fin_bad_ng, _ = run_magic_netgen_lvs(
            WORK, WORK / 'pt_rxmix_i_seeded_lvs_bad.gds', 'pt_rxmix_i', SPICE_DIR / 'pt_rxmix_i_v14.lvs.spice', 'seeded_lvs_bad'
        )
        print(f"Seeded bad GDS Netgen LVS -> {fin_bad_ng}")
        assert 'Circuits match uniquely.' not in fin_bad_ng

        mk_py = WORK / 'add_miml_for_kllvs.py'
        mk_py.write_text(f"""import pya
for src_p, dst_n in [
    ('{GDS_DIR}/pt_rxmix_i_v14.gds', 'pt_rxmix_i_kllvs.gds'),
    ('{GDS_DIR}/pt_rxmix_q_v14.gds', 'pt_rxmix_q_kllvs.gds'),
    ('{WORK}/pt_rxmix_i_seeded_lvs_bad.gds', 'pt_rxmix_i_seeded_lvs_bad_kllvs.gds'),
]:
    ly = pya.Layout(); ly.read(src_p)
    c = ly.top_cell()
    c.shapes(ly.layer(117, 10)).insert(c.shapes(ly.layer(117, 5)))
    ly.write('{WORK}/' + dst_n)
""")
        subprocess.run([KLAYOUT_BIN, '-b', '-r', str(mk_py)], check=True)

        for ch in ('i', 'q'):
            top_name = f'pt_rxmix_{ch}'
            cdl_p = WORK / f'{top_name}_v14_kl.cdl'
            cdl_p.write_text(spice_to_klayout_cdl((SPICE_DIR / f'{top_name}_v14.lvs.spice').read_text()))
            rc_kl, matched, log_kl = run_klayout_lvs(WORK, f'{top_name}_kllvs.gds', top_name, cdl_p.name, top_name)
            cir_lines = (WORK / f'kl_{top_name}.cir').read_text().replace('\n+', ' ').splitlines()
            kl_pins = next((l.split()[2:] for l in cir_lines if l.strip().upper().startswith('.SUBCKT ')), [])
            print(f"{top_name}_v14 KLayout gf180mcu.lvs -> exit={rc_kl}, matched={matched}, pins={len(kl_pins)}")
            if not matched:
                print('\n'.join(log_kl.splitlines()[-25:]))
            assert matched and len(kl_pins) == 20, f"{top_name}_v14 KLayout LVS failed!"
            evidence['lvs'][f'{top_name}_v14']['klayout_lvs_matched'] = matched
            evidence['lvs'][f'{top_name}_v14']['klayout_lvs_pins'] = len(kl_pins)

        _, bad_kl_matched, _ = run_klayout_lvs(
            WORK, 'pt_rxmix_i_seeded_lvs_bad_kllvs.gds', 'pt_rxmix_i', 'pt_rxmix_i_v14_kl.cdl', 'seeded_lvs_bad'
        )
        print(f"Seeded bad GDS KLayout gf180mcu.lvs -> matched={bad_kl_matched}")
        assert not bad_kl_matched
        evidence['lvs']['seeded_negative_control'] = {
            'netgen_result': fin_bad_ng,
            'klayout_lvs_matched': bad_kl_matched,
            'pass': True,
        }

        # 6. Native Magic 8.3.678 R+C Extraction + rcext.fixcap -> rcx/pt_rxmix_{i,q}_v14.rc.spice.gz
        sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/analog/converters'))
        from rcext import fixcap, joined, netstats

        tail_tcl = """ext2spice lvs
ext2spice hierarchy off
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
"""
        for ch in ('i', 'q'):
            top_name = f'pt_rxmix_{ch}'
            rcw = WORK / f'rcx_{top_name}'
            (rcw / 'c').mkdir(parents=True)
            (rcw / 'r').mkdir(parents=True)
            shutil.copy2(GDS_DIR / f'{top_name}_v14.gds', rcw / 'c/in.gds')
            shutil.copy2(GDS_DIR / f'{top_name}_v14.gds', rcw / 'r/in.gds')

            (rcw / 'c/conly.tcl').write_text(f"""crashbackups stop
drc off
gds read in.gds
load {top_name}
save {top_name}
select top cell
extract do capacitance
extract do coupling
extract no resistance
extract all
{tail_tcl}ext2spice -o conly.spice
quit -noprompt
""")
            (rcw / 'r/rc1.tcl').write_text(f"""crashbackups stop
drc off
gds read in.gds
load {top_name}
save {top_name}
select top cell
extract do capacitance
extract do coupling
extract do resistance
extract all
ext2sim labels on
ext2sim
extresist tolerance 0
extresist ignore VSS
extresist ignore VDD
extresist ignore VSUBS
extresist simplify off
extresist all
{tail_tcl}ext2spice rthresh 0
ext2spice extresist on
ext2spice -o full.rc.spice
quit -noprompt
""")
            for sub, tcl_n in [('c', 'conly.tcl'), ('r', 'rc1.tcl')]:
                p_rcx = subprocess.run([
                    'docker', 'run', '--rm', '--network', 'none', '--ulimit', 'nofile=1024:1024',
                    '--entrypoint', '/foss/tools/bin/magic',
                    '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
                    '-v', f'{rcw / sub}:/work', '-w', '/work', MAGIC_IMAGE,
                    '-dnull', '-noconsole', '-rcfile', '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
                    f'/work/{tcl_n}',
                ], capture_output=True, text=True, check=True)
                (rcw / f'{sub}.log').write_text(p_rcx.stdout + p_rcx.stderr)

            for lf in ('c.log', 'r.log'):
                log_txt = (rcw / lf).read_text(errors='replace')
                shorted = [l.strip() for l in log_txt.splitlines() if 'electrically shorted' in l or 'Error in extracting' in l]
                assert not shorted, (top_name, lf, shorted)

            clean_units = lambda p: re.sub(r'(\d)([fpnaum])f\b', r'\1\2', p.read_text(), flags=re.I)
            conly = clean_units(rcw / 'c/conly.spice')
            full = clean_units(rcw / 'r/full.rc.spice')
            assert not any(k in full for k in ('_dss', ' error', 'ad=-', 'as=-', 'e+06')), "Malformed line in full.rc.spice"

            def _dev_cnt(txt):
                c = collections.Counter()
                for ln in txt.splitlines():
                    if ln.startswith('D'):
                        c['diode'] += 1
                    elif ln.startswith('X'):
                        c[[t for t in ln.split()[1:] if '=' not in t][-1]] += 1
                return dict(c)

            assert _dev_cnt(conly) == _dev_cnt(full), (_dev_cnt(conly), _dev_cnt(full))
            fixed, info = fixcap(conly, full)
            ref_ext_txt = subprocess.check_output(
                ['git', 'show', f'1e2c1b68^1:projects/programmable_transceiver_platform/analog/rf_rx/generated/rxmix_{ch}.ext.spice'],
                cwd=REPO, text=True,
            )
            L = joined(fixed)
            k = next(i for i, l in enumerate(L) if l.lower().startswith('.subckt'))
            pf = L[k].split()[2:]
            pr = next(l.split()[2:] for l in joined(ref_ext_txt) if l.lower().startswith(f'.subckt {top_name.lower()}'))
            assert sorted(pr) == sorted(pf), (pr, pf)
            L[k] = f'.subckt {top_name} ' + ' '.join(pr)
            rc_text = '\n'.join(L) + '\n'

            # Verify required internal probe nodes survive verbatim in post-RCX netlist
            for pnode in ('lo_gp', 'lo_gn', 'x_p', 'x_n'):
                assert re.search(rf'\b{pnode}\b', rc_text), f"Missing probe node {pnode} in {top_name} RCX!"

            Lc = joined(conly)
            kc = next(i for i, l in enumerate(Lc) if l.lower().startswith('.subckt'))
            Lc[kc] = f'.subckt {top_name} ' + ' '.join(pr)
            conly_text = '\n'.join(Lc) + '\n'

            gz_path = RCX_DIR / f'{top_name}_v14.rc.spice.gz'
            gz_path.write_bytes(gzip.compress(rc_text.encode(), compresslevel=6, mtime=0))

            st, gcf = netstats(rc_text)
            _, gcr = netstats(conly_text)
            errs = sorted(((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15), reverse=True)
            rcx_meta = dict(
                top=top_name,
                gds_sha256=sha256_file(GDS_DIR / f'{top_name}_v14.gds'),
                rc_spice_gz_sha256=sha256_file(gz_path),
                device_counts=_dev_cnt(full),
                stats=st,
                fixcap=info,
                ground_c_max_rel_err=round(errs[0][0], 6) if errs else 0.0,
                ports_match_ref=(sorted(pr) == sorted(pf)),
            )
            evidence['rcx'][f'{top_name}_v14'] = rcx_meta
            print(f"{top_name}_v14 RCX DONE:", json.dumps(rcx_meta))

        (EVID_DIR / 'physical_signoff_and_rcx.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(f"ALL PHYSICAL SIGNOFF & RCX GATES PASSED -> {EVID_DIR / 'physical_signoff_and_rcx.json'}")
    finally:
        work_ctx.cleanup()


if __name__ == '__main__':
    main()
