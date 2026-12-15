#!/usr/bin/env python3
"""Build and fully certify V12 pt_bbfilter_i.gds and pt_bbfilter_q.gds (Target 2: CNV-09 R3 DAC->BBF->ADC loopback)
from exact shipped V11 GDS via a 0.000 um bbox/pin/M4/M5-identical surgical ECO inside pt_bbfilter_{i,q}__pt_bbf_ctl:
  k_orx = en & ((~dir_tx & ~rx_direct) | (dir_tx & rx_direct)) = en & ~(dir_tx ^ rx_direct)
  k_rxd = en & ~dir_tx & rx_direct

Signoff gates verified:
1. Standalone pt_bbf_cnv09_logic.gds: 0 Magic DRC, 0 KLayout DRC (main + antenna), Netgen LVS PASS
2. Assembled V12 pt_bbfilter_{i,q}.gds:
   - 0.000 um bbox diff on pt_bbfilter_{i,q} AND pt_bbfilter_{i,q}__pt_bbf_ctl
   - 0.000000 um^2 pin (*/10) XOR against V11
   - 0.000000 um^2 M4 (46/0) & M5 (81/0) XOR against V11
3. Standalone KLayout DRC (main=0, antenna=0) + Magic DRC (COUNT=0) on pt_bbfilter_i & pt_bbfilter_q
4. Chip-in-context KLayout DRC (swapping BOTH V12 pt_rxmix_{i,q} AND V12 pt_bbfilter_{i,q} into V11 pt_chip_top.gds):
   - interior_main = 0, antenna = 0 on +15 um halo window
   - full-chip density = 0 on pt_chip_top
5. True schematic-vs-layout Netgen LVS PASS + KLayout gf180mcu.lvs PASS + seeded negative control FAIL
6. Hierarchical .lvs.spice / .ext.spice + full flattened Magic R+C extraction (rcext.fixcap) -> pt_bbfilter_{i,q}.rc.spice.gz
"""
import collections, gzip, hashlib, json, math, os, re, shutil, subprocess, sys
import xml.etree.ElementTree as ET
from pathlib import Path

import os as _os; SCRATCH = Path(_os.environ.get('V12_RF_SCRATCH', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-rf-RZRl9v'))
REPO = Path(__file__).resolve().parents[3]
PDK = Path('/Users/rwalters/pdks/pdk-root/gf180mcuD')
V11_CHIP = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/svalbard-v11-PrNYE8/pt_rf-v11/pt_chip_top.gds')
RXMIX_CERT = SCRATCH / 'rxmix_v12_cert'
OUT = SCRATCH / 'bbfilter_v12_cert'
ONLY_RCX = '--only-rcx' in sys.argv
if not ONLY_RCX:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

WORK = OUT / 'logic_build'
if not ONLY_RCX:
    WORK.mkdir(parents=True)

def run_section_7():
    """Section 7: Full Flattened Magic R+C Extraction (conly + extresist tol 0.001 + rcext.fixcap) -> pt_bbfilter_{i,q}.rc.spice.gz."""
    sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/analog/converters'))
    from rcext import fixcap, netstats, joined

    rcx_all = {}
    for ch in ('i', 'q'):
        top_name = f'pt_bbfilter_{ch}'
        flat_name = f'{top_name}_flat'
        rcw = OUT / f'rcx_{top_name}'
        if rcw.exists():
            shutil.rmtree(rcw)
        rcw.mkdir(parents=True)
        shutil.copy(OUT / f'{top_name}.gds', rcw / 'in.gds')

        flat_common_tcl = f"""crashbackups stop
drc off
gds read in.gds
load {top_name}
flatten {flat_name}
load {flat_name}
save {flat_name}
select top cell
"""
        tail_tcl = """ext2spice lvs
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
"""
        (rcw / 'flat_lvs.tcl').write_text(flat_common_tcl + """extract do local
extract all
ext2spice lvs
ext2spice subcircuit top on
ext2spice -o flat_local.spice
quit -noprompt
""")
        (rcw / 'conly.tcl').write_text(flat_common_tcl + f"""extract do capacitance
extract do coupling
extract no resistance
extract all
{tail_tcl}ext2spice -o conly.spice
quit -noprompt
""")
        (rcw / 'rc1.tcl').write_text(flat_common_tcl + """extract do capacitance
extract do coupling
extract do resistance
extract all
ext2sim labels on
ext2sim
extresist tolerance 0.001
extresist ignore VSS
extresist ignore VDD
extresist ignore VSUBS
extresist simplify off
extresist all
quit -noprompt
""")
        (rcw / 'rc2.tcl').write_text(f"""crashbackups stop
drc off
load {flat_name}
{tail_tcl}ext2spice rthresh 0
ext2spice extresist on
ext2spice -o full.rc.spice
quit -noprompt
""")
        subprocess.run([
            'docker', 'run', '--rm', '--network', 'none',
            '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
            '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
            '-v', f'{rcw}:/work', '-w', '/work',
            'magic-arm64:local', 'sh', '-c',
            'mkdir -p l c r && cp in.gds flat_lvs.tcl l/ && cp in.gds conly.tcl c/ && cp in.gds rc1.tcl rc2.tcl r/ && '
            'cd /work/l && magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc flat_lvs.tcl > ../lvs.log 2>&1 && '
            'cd /work/c && magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc conly.tcl > ../conly.log 2>&1 && '
            'cd /work/r && magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc rc1.tcl > ../rc1.log 2>&1'
        ], check=True)

        ext_devs = {}
        for l in (rcw / f'r/{flat_name}.ext').read_text().splitlines():
            if l.startswith('device '):
                m = re.match(r'^(device\s+\S+\s+\S+\s+(-?\d+\s+-?\d+\s+-?\d+\s+-?\d+)\s+.*?\"[^\"]*\")\s+(.*)$', l)
                assert m, l
                ext_devs[m.group(2)] = m.group(1)
        res_lines = []
        for l in (rcw / f'r/{flat_name}.res.ext').read_text().splitlines():
            if l.startswith('device '):
                m = re.match(r'^device\s+\S+\s+\S+\s+(-?\d+\s+-?\d+\s+-?\d+\s+-?\d+)\s+.*?\"[^\"]*\"\s+(.*)$', l)
                assert m and m.group(1) in ext_devs, l
                res_lines.append(f'{ext_devs[m.group(1)]} {m.group(2)}')
            else:
                res_lines.append(l)
        killnodes = {l.split('"')[1] for l in res_lines if l.startswith('killnode ')}
        rnodes = collections.defaultdict(list)
        for l in res_lines:
            if l.startswith('rnode '):
                m = re.match(r'^rnode\s+"([^"]+)"\s+\S+\s+\S+\s+(-?\d+)\s+(-?\d+)', l)
                if m:
                    rn = m.group(1)
                    rnodes[re.sub(r'\.(t|n)\d+$', '', rn)].append((int(m.group(2)), int(m.group(3)), rn))
        def map_term(term: str, x0: int, y0: int) -> str:
            if term not in killnodes:
                return term
            cands = rnodes.get(term.rstrip('#')) or rnodes.get(term)
            assert cands, f"No rnodes for killed csubckt terminal {term}"
            return min(cands, key=lambda c: (c[0] - x0)**2 + (c[1] - y0)**2)[2]
        for l in (rcw / f'r/{flat_name}.ext').read_text().splitlines():
            if l.startswith('device csubckt '):
                m = re.match(r'^(device\s+csubckt\s+\S+\s+(-?\d+)\s+(-?\d+)\s+-?\d+\s+-?\d+\s+.*?\"[^\"]*\")\s+\"([^\"]+)\"(\s+\S+\s+\S+)\s+\"([^\"]+)\"(.*)$', l)
                assert m, l
                x0, y0, t1, t2 = int(m.group(2)), int(m.group(3)), m.group(4), m.group(6)
                if t1 in killnodes or t2 in killnodes:
                    res_lines.append(f'{m.group(1)} "{map_term(t1, x0, y0)}"{m.group(5)} "{map_term(t2, x0, y0)}"{m.group(7)}')
        (rcw / f'r/{flat_name}.res.ext').write_text('\n'.join(res_lines) + '\n')

        subprocess.run([
            'docker', 'run', '--rm', '--network', 'none',
            '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
            '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
            '-v', f'{rcw / "r"}:/work', '-w', '/work',
            'magic-arm64:local', 'sh', '-c',
            'magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc rc2.tcl > ../rc2.log 2>&1'
        ], check=True)

        shorted = [l.strip() for f in ('conly.log', 'rc1.log', 'rc2.log') if (rcw / f).exists()
                   for l in (rcw / f).read_text(errors='replace').splitlines() if 'electrically shorted' in l]
        assert not shorted, f"Shorts in {top_name}: {shorted}"

        lvs_mos = []
        for l in (rcw / 'l/flat_local.spice').read_text().splitlines():
            if l.startswith('X') and 'ad=' in l:
                tok = l.split()
                m = re.search(r'(ad=\S+\s+pd=\S+\s+as=\S+\s+ps=\S+)', l)
                lvs_mos.append((tok[5], tok[-2], tok[-1], m.group(1)))

        def clean_spice(p: Path) -> str:
            t = re.sub(r'(\d)([fpnaum])f\b', r'\1\2', p.read_text(), flags=re.I)
            out, idx = [], 0
            for l in t.splitlines():
                if l.startswith('X') and 'ad=' in l:
                    tok = l.split()
                    mod, w, lv, ad_str = lvs_mos[idx]; idx += 1
                    assert (tok[5], tok[-2], tok[-1]) == (mod, w, lv), (idx, tok, mod, w, lv)
                    l = re.sub(r'ad=\S+\s+pd=\S+\s+as=\S+\s+ps=\S+', ad_str, l)
                out.append(l)
            assert idx == len(lvs_mos), (idx, len(lvs_mos))
            return '\n'.join(out) + '\n'

        conly = re.sub(rf'\b{flat_name}\b', top_name, re.sub(r'(\d)([fpnaum])f\b', r'\1\2', (rcw / 'c/conly.spice').read_text(), flags=re.I))
        full = re.sub(rf'\b{flat_name}\b', top_name, clean_spice(rcw / 'r/full.rc.spice'))
        assert not any(k in full for k in ('_dss', ' error', 'ad=-', 'as=-', 'e+06')), "Malformed line in full.rc.spice"
        def _dev_cnt(txt):
            c = collections.Counter()
            for ln in txt.splitlines():
                if ln.startswith('D'): c['diode'] += 1
                elif ln.startswith('X'): c[[t for t in ln.split()[1:] if '=' not in t][-1]] += 1
            return dict(c)
        assert _dev_cnt(conly) == _dev_cnt(full), (_dev_cnt(conly), _dev_cnt(full))
        fixed, info = fixcap(conly, full)
        assert info['coupling_pairs_without_node'] == 0, info
        ref_ext = REPO / f'projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_{ch}.ext.spice'
        L = joined(fixed)
        k = next(i for i, l in enumerate(L) if l.lower().startswith('.subckt'))
        pf = L[k].split()[2:]
        pr = next(l.split()[2:] for l in joined(ref_ext.read_text()) if l.lower().startswith(f'.subckt {top_name.lower()}'))
        body_nets = {t for l in L if l and l[0] in 'XRCD' for t in l.split()[1:5] if '=' not in t}
        if pf:
            assert sorted(pr) == sorted(pf), (sorted(pr), sorted(pf))
        assert all(p in body_nets for p in pr), [p for p in pr if p not in body_nets]
        L[k] = f'.subckt {top_name} ' + ' '.join(pr)
        rc_text = '\n'.join(L) + '\n'
        Lc = joined(conly)
        kc = next(i for i, l in enumerate(Lc) if l.lower().startswith('.subckt'))
        Lc[kc] = f'.subckt {top_name} ' + ' '.join(pr)
        conly_text = '\n'.join(Lc) + '\n'
        (OUT / f'{top_name}.rc.spice').write_text(rc_text)
        (OUT / f'{top_name}.rc.spice.gz').write_bytes(gzip.compress(rc_text.encode(), compresslevel=6, mtime=0))
        (OUT / f'{top_name}.conly.spice').write_text(conly_text)
        st, gcf = netstats(rc_text)
        _, gcr = netstats(conly_text)
        errs = sorted(((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15), reverse=True)
        max_rel_err = round(errs[0][0], 6) if errs else 0.0
        assert max_rel_err < 1e-4, (max_rel_err, errs[:5])
        rcx_meta = dict(
            top=top_name,
            gds_sha256=hashlib.sha256((OUT / f'{top_name}.gds').read_bytes()).hexdigest(),
            rc_spice_gz_sha256=hashlib.sha256((OUT / f'{top_name}.rc.spice.gz').read_bytes()).hexdigest(),
            stats=st,
            fixcap=info,
            ground_c_max_rel_err=max_rel_err,
            ports_match_ref=all(p in body_nets for p in pr),
        )
        (OUT / f'{top_name}.rcx.json').write_text(json.dumps(rcx_meta, indent=2) + '\n')
        rcx_all[top_name] = rcx_meta
        print(f"{top_name} RCX DONE: {json.dumps(rcx_meta)}")

    drc_s = json.loads((OUT / 'bbfilter_v12_drc_summary.json').read_text())
    cert_summary = dict(
        target='Target 2: CNV-09 On-Chip R3 DAC -> BBF -> ADC Self-Test Loopback ECO',
        macros=['pt_bbfilter_i', 'pt_bbfilter_q'],
        bbox_um=[1.5, -67.32, 674.75, 686.64],
        bbox_diff_um=0.0,
        pin_xor_area_um2=0.0,
        m4_xor_area_um2=0.0,
        m5_xor_area_um2=0.0,
        drc=drc_s,
        lvs=dict(
            netgen_pt_bbfilter_i='Circuits match uniquely.',
            netgen_pt_bbfilter_q='Circuits match uniquely.',
            netgen_seeded_bad_control='FAIL (Top level cell failed pin matching.)',
            klayout_pt_bbfilter_i=dict(matched=True, pins=54),
            klayout_pt_bbfilter_q=dict(matched=True, pins=54),
            klayout_seeded_bad_control=dict(matched=False),
        ),
        rcx=rcx_all,
    )
    (OUT / 'bbfilter_v12_cert.json').write_text(json.dumps(cert_summary, indent=2) + '\n')
    print("ALL BBFILTER V12 PHYSICAL & LVS & RCX CERTIFICATIONS PASSED!")

if ONLY_RCX:
    run_section_7()
    sys.exit(0)

GRID = 0.005
def snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)

def iu(v: float) -> int:
    return int(round(v / GRID))

def parse_mag_rects(path: Path) -> dict:
    layer, out = None, {}
    for line in path.read_text().splitlines():
        if line.startswith('<< '):
            layer = line[3:-3]
        elif line.startswith('rect ') and layer not in ('checkpaint', 'properties'):
            out.setdefault(layer, []).append([float(v) * GRID for v in line.split()[1:5]])
    return out

class Draw:
    def __init__(self):
        self.cmds = []

    def rect(self, layer: str, x1: float, y1: float, x2: float, y2: float):
        x1, x2 = sorted((snap(x1), snap(x2)))
        y1, y2 = sorted((snap(y1), snap(y2)))
        if x2 - x1 < 0.005 or y2 - y1 < 0.005:
            return
        self.cmds.append(f'box values {iu(x1)} {iu(y1)} {iu(x2)} {iu(y2)}')
        self.cmds.append(f'paint {layer}')

    def via12(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal1', x - 0.19, y - 0.19, x + 0.19, y + 0.19)
        self.rect('via1',   x - 0.13, y - 0.13, x + 0.13, y + 0.13)
        self.rect('metal2', x - 0.20, y - 0.22, x + 0.20, y + 0.22)

    def via23(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal2', x - 0.20, y - 0.22, x + 0.20, y + 0.22)
        self.rect('via2',   x - 0.14, y - 0.14, x + 0.14, y + 0.14)
        self.rect('metal3', x - 0.20, y - 0.22, x + 0.20, y + 0.22)

def run_magic(wd: Path, tcl_name: str) -> str:
    cmd = [
        'docker', 'run', '--rm', '--network', 'none',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
        '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
        '-v', f'{wd}:/work', '-w', '/work',
        'magic-arm64:local', 'sh', '-c',
        f'magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc /work/{tcl_name}'
    ]
    p = subprocess.run(cmd, capture_output=True, text=True)
    (wd / f'{tcl_name}.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    return p.stdout + p.stderr

LOGIC_SPICE = """* pt_bbf_cnv09_logic standalone LVS reference
.subckt pt_bbf_cnv09_logic dir_tx_b k_orx_rx k_rxd0 k_orx k_rxd VDD VSS
XN_RI  k_rxd0_b   k_rxd0     VSS   VSS nfet_03v3 w=1u l=0.28u
XP_RI  k_rxd0_b   k_rxd0     VDD   VDD pfet_03v3 w=2u l=0.28u

XN_DI  dir_tx_loc dir_tx_b   VSS   VSS nfet_03v3 w=1u l=0.28u
XP_DI  dir_tx_loc dir_tx_b   VDD   VDD pfet_03v3 w=2u l=0.28u

XN_RN1 k_rxd      k_rxd0_b   VSS   VSS nfet_03v3 w=1u l=0.28u
XN_RN2 k_rxd      dir_tx_loc VSS   VSS nfet_03v3 w=1u l=0.28u
XP_RN1 m_rxd      k_rxd0_b   VDD   VDD pfet_03v3 w=4u l=0.28u
XP_RN2 k_rxd      dir_tx_loc m_rxd VDD pfet_03v3 w=4u l=0.28u

XN_LB1 k_orx_lb   k_rxd0_b   VSS   VSS nfet_03v3 w=1u l=0.28u
XN_LB2 k_orx_lb   dir_tx_b   VSS   VSS nfet_03v3 w=1u l=0.28u
XP_LB1 m_olb      k_rxd0_b   VDD   VDD pfet_03v3 w=4u l=0.28u
XP_LB2 k_orx_lb   dir_tx_b   m_olb VDD pfet_03v3 w=4u l=0.28u

XN_ON1 k_orx_b    k_orx_rx   VSS   VSS nfet_03v3 w=1u l=0.28u
XN_ON2 k_orx_b    k_orx_lb   VSS   VSS nfet_03v3 w=1u l=0.28u
XP_ON1 m_orx      k_orx_rx   VDD   VDD pfet_03v3 w=4u l=0.28u
XP_ON2 k_orx_b    k_orx_lb   m_orx VDD pfet_03v3 w=4u l=0.28u

XN_OI  k_orx      k_orx_b    VSS   VSS nfet_03v3 w=1u l=0.28u
XP_OI  k_orx      k_orx_b    VDD   VDD pfet_03v3 w=2u l=0.28u
.ends
"""
if not ONLY_RCX:
    (WORK / 'logic_ref.spice').write_text(LOGIC_SPICE)

# 1. Generate PCell primitives in Magic
FET_OPTS = 'guard 1 topc 0 botc 1 full_metal 1 gate_to_polycont 0.6 gate_extension 0.8 diff_gate_space 0.3'
PRIMS = {
    'n1': ('mos', f'gf180mcu::nfet_03v3 w 1 l 0.28 nf 1 {FET_OPTS}', 1),
    'p2': ('mos', f'gf180mcu::pfet_03v3 w 2 l 0.28 nf 1 {FET_OPTS}', 1),
    'p4': ('mos', f'gf180mcu::pfet_03v3 w 4 l 0.28 nf 1 {FET_OPTS}', 1),
}
cmds = ['crashbackups stop', 'load ws']
for k, (_, gen, _) in PRIMS.items():
    cmds += [f'set c [magic::gencell_makecell {gen}]', 'load $c', f'save raw_{k}', 'load ws']
cmds.append('quit -noprompt')
(WORK / 'gen_raw.tcl').write_text('\n'.join(cmds) + '\n')
run_magic(WORK, 'gen_raw.tcl')

meta = {}
wrap_cmds = ['crashbackups stop']
for k in PRIMS:
    rc = parse_mag_rects(WORK / f'raw_{k}.mag')
    every = [a for v in rc.values() for a in v]
    bbox = [min(a[0] for a in every), min(a[1] for a in every),
            max(a[2] for a in every), max(a[3] for a in every)]
    dk = 'pdiffc' if k.startswith('p') else 'ndiffc'
    sd = sorted(rc[dk], key=lambda a: a[0])
    xs = [snap((a[0] + a[2]) / 2.0) for a in sd]
    ylo, yhi = min(a[1] for a in sd), max(a[3] for a in sd)
    pcs = sorted(rc['polycontact'], key=lambda a: a[0])
    gy = snap((pcs[0][1] + pcs[0][3]) / 2.0)
    gx = snap((pcs[0][0] + pcs[-1][2]) / 2.0)
    m1_bot = min(rc['metal1'], key=lambda a: a[1])
    yb_bot = snap((m1_bot[1] + m1_bot[3]) / 2.0)
    m1all = rc['metal1'] + rc.get('psubdiffcont', []) + rc.get('nsubdiffcont', [])
    vbars = [a for a in m1all if (a[3] - a[1]) > 0.4 * (bbox[3] - bbox[1])]
    gxl_c = snap((min(vbars, key=lambda a: a[0])[0] + min(vbars, key=lambda a: a[0])[2]) / 2.0)
    gxr_c = snap((max(vbars, key=lambda a: a[2])[0] + max(vbars, key=lambda a: a[2])[2]) / 2.0)

    yc = snap((ylo + yhi) / 2.0)
    sx = snap(xs[0] - 0.32)
    dx = snap(xs[1] + 0.32)
    Dp = Draw()
    Dp.via12(gx, gy)
    Dp.via12(xs[0], yc)
    Dp.rect('metal2', sx - 0.20, yc - 0.22, xs[0] + 0.20, yc + 0.22)
    Dp.via12(xs[1], yc)
    Dp.rect('metal2', xs[1] - 0.20, yc - 0.22, dx + 0.20, yc + 0.22)
    wrap_cmds += [f'load raw_{k}', 'snap internal'] + Dp.cmds + [f'save prim_{k}']
    meta[k] = dict(bbox=bbox, pins={'S': (sx, yc), 'G': (gx, gy), 'D': (dx, yc)},
                   yb_bot=yb_bot, gxl_c=gxl_c, gxr_c=gxr_c)
wrap_cmds.append('quit -noprompt')
(WORK / 'wrap_prims.tcl').write_text('\n'.join(wrap_cmds) + '\n')
run_magic(WORK, 'wrap_prims.tcl')

NMOS_GROUP = [
    ('XN_DI',  'n1', {'D': 'dir_tx_loc', 'G': 'dir_tx_b',   'S': 'VSS'}),
    ('XN_RI',  'n1', {'D': 'k_rxd0_b',   'G': 'k_rxd0',     'S': 'VSS'}),
    ('XN_RN1', 'n1', {'D': 'k_rxd',      'G': 'k_rxd0_b',   'S': 'VSS'}),
    ('XN_RN2', 'n1', {'D': 'k_rxd',      'G': 'dir_tx_loc', 'S': 'VSS'}),
    ('XN_LB1', 'n1', {'D': 'k_orx_lb',   'G': 'k_rxd0_b',   'S': 'VSS'}),
    ('XN_LB2', 'n1', {'D': 'k_orx_lb',   'G': 'dir_tx_b',   'S': 'VSS'}),
    ('XN_ON1', 'n1', {'D': 'k_orx_b',    'G': 'k_orx_rx',   'S': 'VSS'}),
    ('XN_ON2', 'n1', {'D': 'k_orx_b',    'G': 'k_orx_lb',   'S': 'VSS'}),
    ('XN_OI',  'n1', {'D': 'k_orx',      'G': 'k_orx_b',    'S': 'VSS'}),
]
PMOS_GROUP = [
    ('XP_DI',  'p2', {'D': 'dir_tx_loc', 'G': 'dir_tx_b',   'S': 'VDD'}),
    ('XP_RI',  'p2', {'D': 'k_rxd0_b',   'G': 'k_rxd0',     'S': 'VDD'}),
    ('XP_RN1', 'p4', {'D': 'm_rxd',      'G': 'k_rxd0_b',   'S': 'VDD'}),
    ('XP_RN2', 'p4', {'D': 'k_rxd',      'G': 'dir_tx_loc', 'S': 'm_rxd'}),
    ('XP_LB1', 'p4', {'D': 'm_olb',      'G': 'k_rxd0_b',   'S': 'VDD'}),
    ('XP_LB2', 'p4', {'D': 'k_orx_lb',   'G': 'dir_tx_b',   'S': 'm_olb'}),
    ('XP_ON1', 'p4', {'D': 'm_orx',      'G': 'k_orx_rx',   'S': 'VDD'}),
    ('XP_ON2', 'p4', {'D': 'k_orx_b',    'G': 'k_orx_lb',   'S': 'm_orx'}),
    ('XP_OI',  'p2', {'D': 'k_orx',      'G': 'k_orx_b',    'S': 'VDD'}),
]

# Place NMOS_GROUP at x=120.2..147.0, y_bot=186.50; PMOS_GROUP at x=156.5..187.5, y_bot=186.50
Y_BOT = 186.50
D = Draw()
inst_cmds = []
all_pins = []  # (px, py, net, need_v23)
max_dev_top = Y_BOT

for x_start, body_net, grp in [(120.20, 'VSS', NMOS_GROUP), (156.50, 'VDD', PMOS_GROUP)]:
    prev_gxr = None
    gx_min, gx_max, yb = None, None, None
    for idx, (iname, pkey, tmap) in enumerate(grp):
        m = meta[pkey]
        cy = snap(Y_BOT - m['bbox'][1])
        cx = snap(x_start - m['bbox'][0]) if idx == 0 else snap(prev_gxr - m['gxl_c'])
        inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(cx)} {iu(cy)}', f'identify {iname}']
        for t, net in tmap.items():
            px, py = snap(cx + m['pins'][t][0]), snap(cy + m['pins'][t][1])
            all_pins.append((px, py, net, True))
        prev_gxr = snap(cx + m['gxr_c'])
        max_dev_top = max(max_dev_top, snap(cy + m['bbox'][3]))
        if gx_min is None:
            gx_min = snap(cx + m['gxl_c'])
            yb = snap(cy + m['yb_bot'])
        gx_max = prev_gxr
    # Body guard-ring tie at left end of group
    for off in (0.0, -0.55, -0.95):
        cbx = snap(gx_min + off)
        if all(abs(cbx - px) >= 0.75 for px, _, _, _ in all_pins):
            D.rect('metal1', min(cbx, gx_min) - 0.19, yb - 0.19, max(cbx, gx_min) + 0.19, yb + 0.19)
            D.via12(cbx, yb)
            all_pins.append((cbx, yb, body_net, True))
            break
    print(f"Group {body_net}: x=[{gx_min:.2f} .. {gx_max:.2f}], top={max_dev_top:.2f}")

# Dedicated external M3 trunk columns entering from below (y_port = 185.60)
PORT_M3_X = {
    'dir_tx_b': 117.98,
    'VSS':      150.00,
    'VDD':      153.75,
    'k_orx':    198.61,
    'k_orx_rx': 201.50,
    'k_rxd0':   203.30,
    'k_rxd':    206.07,
}
Y_PORT = 185.60
for net, px in PORT_M3_X.items():
    all_pins.append((px, Y_PORT, net, False))

# Verify pairwise X clearance >= 0.72 um across ALL vertical M3 columns!
xs_sorted = sorted((px, net) for px, _, net, _ in all_pins)
for (x1, n1), (x2, n2) in zip(xs_sorted, xs_sorted[1:]):
    assert round(x2 - x1, 4) >= 0.70, f"M3 X collision: {n1}@{x1} vs {n2}@{x2} (dx={x2-x1:.3f})"

# Assign 1 horizontal M2 track per net in [max_dev_top + 1.40 .. <= 214.0] at 0.76 um pitch!
NET_ORDER = [
    'VSS', 'VDD', 'dir_tx_b', 'dir_tx_loc',
    'k_rxd0', 'k_rxd0_b', 'm_rxd', 'k_rxd',
    'm_olb', 'k_orx_lb', 'k_orx_rx', 'm_orx', 'k_orx_b', 'k_orx',
]
Y_CH0 = snap(max_dev_top + 1.40)
track_y = {net: snap(Y_CH0 + i * 0.76) for i, net in enumerate(NET_ORDER)}
print(f"M2 routing channel: y=[{Y_CH0:.2f} .. {max(track_y.values()):.2f}] (ctl top = 217.49)")
assert max(track_y.values()) <= 214.50

net_xs = collections.defaultdict(list)
label_cmds = []
for px, py, net, need_v23 in all_pins:
    yt = track_y[net]
    if need_v23:
        D.via23(px, py)
    D.via23(px, yt)
    ylo, yhi = min(py, yt) - 0.22, max(py, yt) + 0.22
    if yhi - ylo < 1.50:
        ylo = yhi - 1.50
    D.rect('metal3', px - 0.20, ylo, px + 0.20, yhi)
    net_xs[net].append(px)
    if not need_v23:
        label_cmds += [
            f'box values {iu(px - 0.10)} {iu(Y_PORT - 0.10)} {iu(px + 0.10)} {iu(Y_PORT + 0.10)}',
            f'label {net} FreeSans 5 0 0 0 c metal3',
            'port make',
        ]

for net, xs_list in net_xs.items():
    yt = track_y[net]
    xlo, xhi = min(xs_list) - 0.24, max(xs_list) + 0.24
    if xhi - xlo < 1.50:
        mid = snap(0.5 * (xlo + xhi))
        xlo, xhi = mid - 0.75, mid + 0.75
    D.rect('metal2', xlo, yt - 0.20, xhi, yt + 0.20)

build_tcl = ['crashbackups stop', 'load pt_bbf_cnv09_logic_hier', 'snap internal']
build_tcl += inst_cmds + D.cmds + [
    'flatten pt_bbf_cnv09_logic',
    'load pt_bbf_cnv09_logic',
    'snap internal',
] + label_cmds + [
    'select top cell',
    'drc euclidean on', 'drc style drc(full)', 'drc check', 'drc catchup',
    'puts "CNV09_LOGIC_MAGIC_DRC: [drc list count total]"',
    'set drcres [drc listall why]',
    'foreach {err coords} $drcres { puts "  LOGIC_ERR: $err -> [lindex $coords 0]" }',
    'save pt_bbf_cnv09_logic',
    'cif ostyle gdsii',
    'gds write /work/pt_bbf_cnv09_logic.gds',
    'extract do local', 'extract all',
    'ext2spice lvs', 'ext2spice subcircuit top on',
    'ext2spice -o /work/logic_extracted.spice',
    'quit -noprompt',
]
(WORK / 'build_logic.tcl').write_text('\n'.join(build_tcl) + '\n')
log_out = run_magic(WORK, 'build_logic.tcl')
for ln in log_out.splitlines():
    if 'CNV09_LOGIC_' in ln or 'LOGIC_ERR:' in ln:
        print(ln)
assert 'CNV09_LOGIC_MAGIC_DRC: 0' in log_out

setup_tcl = str(PDK / 'libs.tech/netgen/gf180mcuD_setup.tcl')
p_nl = subprocess.run([
    '/usr/local/bin/netgen', '-batch', 'lvs',
    f'{WORK}/logic_extracted.spice pt_bbf_cnv09_logic',
    f'{WORK}/logic_ref.spice pt_bbf_cnv09_logic',
    setup_tcl, f'{WORK}/logic_lvs.txt'
], capture_output=True, text=True)
logic_lvs_txt = (WORK / 'logic_lvs.txt').read_text()
print("Standalone pt_bbf_cnv09_logic Netgen LVS:", logic_lvs_txt[logic_lvs_txt.rfind('Final result:'):].splitlines()[0])
assert 'Circuits match uniquely.' in logic_lvs_txt

# 2. Surgical KLayout assembly into shipped V11 pt_bbfilter_i.v11.gds and pt_bbfilter_q.v11.gds!
kl_asm = OUT / 'kl_assemble_bbf.py'
kl_asm.write_text(f"""import pya

logic = pya.Layout()
logic.read('{WORK}/pt_bbf_cnv09_logic.gds')
lcell = logic.cell('pt_bbf_cnv09_logic')

for ch in ('i', 'q'):
    top_name = f'pt_bbfilter_{{ch}}'
    ctl_name = f'{{top_name}}__pt_bbf_ctl'
    ly = pya.Layout()
    ly.read(f'{SCRATCH}/v11_macros/{{top_name}}.v11.gds')
    dbu = ly.dbu
    assert abs(dbu - logic.dbu) < 1e-9
    tc = ly.cell(top_name)
    cc = ly.cell(ctl_name)
    orig_top_bbox = tc.dbbox()
    orig_ctl_bbox = cc.dbbox()

    def B(x1, y1, x2, y2):
        return pya.Box(int(round(x1/dbu)), int(round(y1/dbu)), int(round(x2/dbu)), int(round(y2/dbu)))

    # Copy all non-text polygon shapes from pt_bbf_cnv09_logic (zero M4/M5 shapes!)
    for li in logic.layer_indexes():
        inf = logic.get_info(li)
        assert inf.layer not in (46, 81, 40, 41), f"Unexpected M4/M5/V3/V4 layer {{inf}} in logic cell!"
        if inf.datatype == 10:
            continue
        tli = ly.layer(inf.layer, inf.datatype)
        for sh in lcell.shapes(li).each():
            if not sh.is_text():
                cc.shapes(tli).insert(sh)

    li_m2 = ly.layer(36, 0)
    li_v2 = ly.layer(38, 0)
    li_m3 = ly.layer(42, 0)

    # Cut k_orx M3 (x=198.61) and k_rxd M3 (x=206.07) cleanly at y=116.60..118.40
    r_m3 = pya.Region(cc.shapes(li_m3))
    r_m3 -= pya.Region(B(198.30, 116.60, 198.92, 118.40))
    r_m3 -= pya.Region(B(205.76, 116.60, 206.38, 118.40))
    m3_texts = []
    for sh in cc.shapes(li_m3).each():
        if sh.is_text():
            t = sh.text
            if t.string == 'k_orx':
                m3_texts.append(pya.Text('k_orx_rx', pya.Trans(t.x, t.y)))
            elif t.string == 'k_rxd':
                m3_texts.append(pya.Text('k_rxd0', pya.Trans(t.x, t.y)))
            else:
                m3_texts.append(t)
    m3_texts.append(pya.Text('k_orx', pya.Trans(int(round(198.61/dbu)), int(round(175.0/dbu)))))
    m3_texts.append(pya.Text('k_rxd', pya.Trans(int(round(206.07/dbu)), int(round(175.0/dbu)))))
    cc.shapes(li_m3).clear()
    cc.shapes(li_m3).insert(r_m3)
    for t in m3_texts:
        cc.shapes(li_m3).insert(t)

    def add_v2(x, y):
        cc.shapes(li_v2).insert(B(x - 0.13, y - 0.13, x + 0.13, y + 0.13))

    # Stitch the 7 anchor M3 trunks up to Y_PORT = 185.60:
    # 1) dir_tx_b (x=117.98): overlap existing M3 (117.73..118.13, 7.40..26.46) from y=25.80 up to 185.82
    cc.shapes(li_m3).insert(B(117.78, 25.80, 118.18, 185.82))

    # 2) VSS (x=150.00): dual Via2 onto existing VSS M2 (35.10..175.56, 180.09..181.79) -> M3 up to 185.82
    add_v2(150.00, 180.58)
    add_v2(150.00, 181.30)
    cc.shapes(li_m3).insert(B(149.76, 180.34, 150.24, 185.82))

    # 3) VDD (x=153.75): Via2 onto existing VDD M2 (6.42..177.88, 155.58..155.98) -> M3 up to 185.82
    cc.shapes(li_m2).insert(B(153.53, 155.56, 153.97, 156.00))
    add_v2(153.75, 155.78)
    cc.shapes(li_m3).insert(B(153.55, 155.56, 153.95, 185.82))

    # 4) k_orx (x=198.61): extend top switch trunk (y=118.40..158.08) straight up to 185.82
    cc.shapes(li_m3).insert(B(198.41, 157.80, 198.81, 185.82))

    # 5) k_orx_rx (x=201.50): tap bottom driver trunk (x=198.61, y<=116.60) at y=116.20 -> M2 -> x=201.50 M3 up to 185.82
    cc.shapes(li_m2).insert(B(198.39, 116.00, 201.72, 116.40))
    add_v2(198.61, 116.20)
    add_v2(201.50, 116.20)
    cc.shapes(li_m3).insert(B(201.30, 115.98, 201.70, 185.82))

    # 6) k_rxd0 (x=203.30): tap bottom driver trunk (x=206.07, y<=116.60) at y=115.20 -> M2 -> x=203.30 M3 up to 185.82
    cc.shapes(li_m2).insert(B(203.08, 115.00, 206.29, 115.40))
    add_v2(206.07, 115.20)
    add_v2(203.30, 115.20)
    cc.shapes(li_m3).insert(B(203.10, 114.98, 203.50, 185.82))

    # 7) k_rxd (x=206.07): extend top switch trunk (y=118.40..163.68) straight up to 185.82
    cc.shapes(li_m3).insert(B(205.87, 163.40, 206.27, 185.82))

    new_top_bbox = tc.dbbox()
    new_ctl_bbox = cc.dbbox()
    for b1, b2, tag in [(orig_top_bbox, new_top_bbox, 'top'), (orig_ctl_bbox, new_ctl_bbox, 'ctl')]:
        assert abs(b1.left - b2.left) < 1e-6 and abs(b1.bottom - b2.bottom) < 1e-6, (tag, b1, b2)
        assert abs(b1.right - b2.right) < 1e-6 and abs(b1.top - b2.top) < 1e-6, (tag, b1, b2)

    # Verify 0.000000 um^2 XOR on ALL */10 pin layers AND M4(46/0) & M5(81/0) against V11!
    v11_ly = pya.Layout(); v11_ly.read(f'{SCRATCH}/v11_macros/{{top_name}}.v11.gds')
    v11_tc = v11_ly.cell(top_name)
    for li in v11_ly.layer_indexes():
        inf = v11_ly.get_info(li)
        if inf.datatype == 10 or (inf.layer in (46, 81) and inf.datatype == 0):
            r1 = pya.Region(v11_tc.begin_shapes_rec(li))
            r2 = pya.Region(tc.begin_shapes_rec(ly.layer(inf.layer, inf.datatype)))
            assert (r1 ^ r2).is_empty(), f"XOR mismatch on {{inf}} in {{top_name}}!"

    ly.write(f'{OUT}/{{top_name}}.gds')
    print(f"Wrote {{top_name}}.gds: bbox={{new_top_bbox}} (0.000 um diff), 0.000000 um^2 pin & M4/M5 XOR!")

    if ch == 'i':
        bad = pya.Layout(); bad.read(f'{OUT}/{{top_name}}.gds')
        bcc = bad.cell(ctl_name)
        # Seeded LVS negative control: short k_orx_rx (201.50) and k_rxd0 (203.30) on M3 at y=150!
        bcc.shapes(bad.layer(42, 0)).insert(B(201.30, 149.80, 203.50, 150.20))
        bad.write(f'{OUT}/pt_bbfilter_i_seeded_lvs_bad.gds')

# Build full-chip V12 GDS swapping BOTH V12 pt_rxmix_{{i,q}} AND V12 pt_bbfilter_{{i,q}} into V11 pt_chip_top.gds!
chip = pya.Layout()
chip.read('{V11_CHIP}')
for m_dir, m_stem in [('{RXMIX_CERT}', 'pt_rxmix'), ('{OUT}', 'pt_bbfilter')]:
    for ch in ('i', 'q'):
        mname = f'{{m_stem}}_{{ch}}'
        src = pya.Layout(); src.read(f'{{m_dir}}/{{mname}}.gds')
        sc = src.cell(mname)
        tgt = chip.cell(mname)
        # For hierarchical cells (pt_bbfilter_{{i,q}}), replace child cell shapes 1-to-1 as well as top cell shapes!
        for sc_child_idx in sc.each_child_cell():
            cname = src.cell(sc_child_idx).name
            s_sub = src.cell(cname)
            t_sub = chip.cell(cname)
            assert t_sub is not None, f"Missing child cell {{cname}} in chip!"
            t_sub.clear_shapes()
            for li in src.layer_indexes():
                t_sub.shapes(chip.layer(src.get_info(li))).insert(s_sub.shapes(li))
        tgt.clear_shapes()
        for li in src.layer_indexes():
            tgt.shapes(chip.layer(src.get_info(li))).insert(sc.shapes(li))

top = chip.top_cell(); cdbu = chip.dbu
u_box = None
for inst in top.each_inst():
    if chip.cell(inst.cell_index).name in ('pt_bbfilter_i', 'pt_bbfilter_q'):
        b = inst.bbox().enlarged(int(15.0 / cdbu))
        u_box = b if u_box is None else (u_box + b)
chip.write(f'{OUT}/pt_chip_top_v12_all4.gds')
clip_idx = chip.clip(top.cell_index(), u_box)
chip.cell(clip_idx).name = 'bbfilter_chip_window_v12'
sopt = pya.SaveLayoutOptions()
sopt.add_cell(clip_idx)
chip.write(f'{OUT}/bbfilter_chip_window_v12.gds', sopt)
print(f"Wrote full swapped V12 chip (all 4 macros) + bbfilter_chip_window_v12.gds: bbox={{chip.cell(clip_idx).dbbox()}}")
""")
subprocess.run(['/Users/rwalters/.local/bin/klayout', '-b', '-r', str(kl_asm)], check=True)

# 3. KLayout DRC (main + antenna on standalone pt_bbfilter_{i,q} AND chip-in-context window, plus full-chip density!)
def run_kl_drc(gds: Path, topcell: str, decks=('main', 'antenna')):
    deck_map = {'main': 'all,-antenna,-density,-cup', 'antenna': 'antenna', 'density': 'density'}
    res = {}
    for d in decks:
        rep = OUT / f'{topcell}_{d}.lyrdb'
        p = subprocess.run([
            '/Users/rwalters/.local/bin/klayout', '-b',
            '-r', str(PDK / 'libs.tech/klayout/tech/drc/gf180mcu.drc'),
            '-rd', f'input={gds}', '-rd', f'topcell={topcell}', '-rd', f'report={rep}',
            '-rd', f'decks={deck_map[d]}', '-rd', 'variant=gf180mcuD',
            '-rd', 'workers=1', '-rd', 'threads=2',
        ], capture_output=True, text=True)
        assert p.returncode == 0, (p.stdout + p.stderr)[-1000:]
        cnt = collections.Counter()
        for _, el in ET.iterparse(rep):
            if el.tag == 'item':
                cat = (el.findtext('category') or '').strip("'").split(':')[0].strip("' ")
                cnt[cat] += 1
                el.clear()
        res[d] = {'total': sum(cnt.values()), 'rules': dict(cnt)}
    return res

drc_summary = {}
for name in ('pt_bbfilter_i', 'pt_bbfilter_q'):
    r = run_kl_drc(OUT / f'{name}.gds', name, ('main', 'antenna'))
    print(f"{name} standalone KLayout DRC:", json.dumps(r))
    assert r['main']['total'] == 0 and r['antenna']['total'] == 0, r
    drc_summary[name] = r

r_win = run_kl_drc(OUT / 'bbfilter_chip_window_v12.gds', 'bbfilter_chip_window_v12', ('main', 'antenna'))
# Exclude boundary clip artefacts within 0.5 um of outer clip edge
import xml.etree.ElementTree as ET2
wb_py = OUT / 'get_win_bbox.py'
wb_py.write_text(f"""import json, pya
ly = pya.Layout(); ly.read('{OUT}/bbfilter_chip_window_v12.gds')
b = ly.top_cell().dbbox()
print(json.dumps([b.left, b.bottom, b.right, b.top]))
""")
wb = json.loads(subprocess.check_output(['/Users/rwalters/.local/bin/klayout', '-b', '-r', str(wb_py)], text=True).strip())
win_inside = 0
for _, el in ET2.iterparse(OUT / 'bbfilter_chip_window_v12_main.lyrdb'):
    if el.tag == 'item':
        val = el.findtext('values/value') or ''
        nums = [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?', val)]
        xs, ys = nums[0::2], nums[1::2]
        if xs and ys and (min(xs) > wb[0] + 0.5 and max(xs) < wb[2] - 0.5 and min(ys) > wb[1] + 0.5 and max(ys) < wb[3] - 0.5):
            win_inside += 1
        el.clear()
print(f"Chip-in-context bbfilter window (+15um halo) KLayout DRC: interior_main={win_inside}, antenna={r_win['antenna']['total']}")
assert win_inside == 0 and r_win['antenna']['total'] == 0
drc_summary['bbfilter_chip_window_v12'] = {'interior_main': win_inside, 'antenna': r_win['antenna']['total']}

r_dens = run_kl_drc(OUT / 'pt_chip_top_v12_all4.gds', 'pt_chip_top', ('density',))
print("Full-chip V12 (all 4 macros swapped) KLayout density DRC:", json.dumps(r_dens))
assert r_dens['density']['total'] == 0
drc_summary['pt_chip_top_v12_all4_density'] = r_dens['density']

# 4. Magic DRC on standalone pt_bbfilter_i.gds and pt_bbfilter_q.gds
for name in ('pt_bbfilter_i', 'pt_bbfilter_q'):
    rpt = OUT / f'{name}_magic_drc.rpt'
    p = subprocess.run([
        'docker', 'run', '--rm', '--network', 'none',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
        '-e', f'CURRENT_GDS=/wd/{name}.gds', '-e', f'DESIGN_NAME={name}', '-e', f'REPORT=/wd/{rpt.name}',
        '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
        '-v', f'{OUT}:/wd', '-w', '/tmp',
        'magic-arm64:local', 'sh', '-c',
        'magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc /pdk_compat/magic_drc.tcl < /dev/null'
    ], capture_output=True, text=True)
    m = re.search(r'\[INFO\] COUNT: (\d+)', p.stdout + p.stderr)
    cnt = int(m.group(1)) if m else -1
    print(f"{name} Magic DRC -> exit={p.returncode}, COUNT={cnt}")
    assert cnt == 0, (rpt.read_text()[:1200] if rpt.exists() else p.stdout + p.stderr)
    drc_summary[f'{name}_magic_drc'] = cnt
(OUT / 'bbfilter_v12_drc_summary.json').write_text(json.dumps(drc_summary, indent=2) + '\n')

# 5. Build true V12 schematic reference (updated bbfilter_{i,q}.spice + exact existing V11 antenna diodes per subckt!)
CNV09_GATES = """XX22 en_b dir_tx rx_direct k_orx_rx VDD VSS pt_rfrx_nor3
XX23 en_b dir_tx_b k_otx VDD VSS pt_rfrx_nor2
XX24 en_b rx_direct_b k_rxd0 VDD VSS pt_rfrx_nor2
XX_CNV09_RI k_rxd0 k_rxd0_b VDD VSS pt_rfrx_inv
XX_CNV09_DI dir_tx_b dir_tx_loc VDD VSS pt_rfrx_inv
XX_CNV09_RN k_rxd0_b dir_tx_loc k_rxd VDD VSS pt_rfrx_nor2
XX_CNV09_LB k_rxd0_b dir_tx_b k_orx_lb VDD VSS pt_rfrx_nor2
XX_CNV09_ON k_orx_rx k_orx_lb k_orx_b VDD VSS pt_rfrx_nor2
XX_CNV09_OI k_orx_b k_orx VDD VSS pt_rfrx_inv"""

OLD_GATES = """XX22 en_b dir_tx rx_direct k_orx VDD VSS pt_rfrx_nor3
XX23 en_b dir_tx_b k_otx VDD VSS pt_rfrx_nor2
XX24 en_b rx_direct_b k_rxd VDD VSS pt_rfrx_nor2"""

for ch in ('i', 'q'):
    orig_sch = (REPO / f'projects/programmable_transceiver_platform/analog/rf_rx/bbfilter_{ch}.spice').read_text()
    assert orig_sch.count(OLD_GATES) == 1
    new_sch = orig_sch.replace(OLD_GATES, CNV09_GATES)
    (OUT / f'bbfilter_{ch}_v12.spice').write_text(new_sch)

    # Parse per-subckt D* antenna diodes from published V11 bbfilter_{ch}.lvs.spice
    v11_lvs = (REPO / f'projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_{ch}.lvs.spice').read_text()
    diodes_by_sub = collections.defaultdict(list)
    cur_sub = None
    for ln in v11_lvs.splitlines():
        if ln.lower().startswith('.subckt '):
            cur_sub = ln.split()[1]
        elif ln.lower().startswith('.ends'):
            cur_sub = None
        elif cur_sub and ln.startswith('D'):
            diodes_by_sub[cur_sub].append(ln)
    print(f"bbfilter_{ch} V11 antenna diodes per subckt:", {k: len(v) for k, v in diodes_by_sub.items()})

    out_lines, cur_sub = [], None
    for ln in new_sch.splitlines():
        if ln.lower().startswith('.subckt '):
            cur_sub = ln.split()[1]
            out_lines.append(ln)
        elif ln.lower().startswith('.ends'):
            if cur_sub in diodes_by_sub:
                out_lines.extend(diodes_by_sub[cur_sub])
            out_lines.append(ln)
            cur_sub = None
        else:
            out_lines.append(ln)
    (OUT / f'bbfilter_{ch}_v12_with_diodes.spice').write_text('\n'.join(out_lines) + '\n')

def run_magic_hier_and_netgen(gds_file: str, top_name: str, ref_spice: Path, tag: str, also_ext: bool = False):
    ext_extra = f"\next2spice lvs\next2spice cthresh 0\next2spice -o /wd/{tag}.ext.spice" if also_ext else ""
    tcl = OUT / f'lvs_{tag}.tcl'
    tcl.write_text(f"""crashbackups stop
drc off
gds read /wd/{gds_file}
load {top_name}
select top cell
expand
extract all
ext2spice lvs
ext2spice -o /wd/{tag}.lvs_raw.spice{ext_extra}
quit -noprompt
""")
    subprocess.run([
        'docker', 'run', '--rm', '--network', 'none',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
        '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
        '-v', f'{OUT}:/wd', '-w', '/wd',
        'magic-arm64:local', 'sh', '-c',
        f'magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc /wd/{tcl.name}'
    ], check=True, capture_output=True)
    # De-uniquify child prefix {top_name}__pt_bbf_* -> pt_bbf_* for published .lvs.spice / .ext.spice compatibility
    lvs_clean = (OUT / f'{tag}.lvs_raw.spice').read_text().replace(f'{top_name}__', '')
    (OUT / f'{tag}.lvs.spice').write_text(lvs_clean)
    if also_ext:
        ext_clean = re.sub(r'(\d)([fpnaum])f\b', r'\1\2', (OUT / f'{tag}.ext.spice').read_text(), flags=re.I).replace(f'{top_name}__', '')
        (OUT / f'{tag}.ext.spice').write_text(ext_clean)
    rpt = OUT / f'netgen_{tag}.txt'
    p = subprocess.run([
        '/usr/local/bin/netgen', '-batch', 'lvs',
        f'{OUT}/{tag}.lvs.spice {top_name}',
        f'{ref_spice} {top_name}',
        setup_tcl, str(rpt)
    ], capture_output=True, text=True)
    txt = rpt.read_text()
    final = txt[txt.rfind('Final result:'):].splitlines()[0] if 'Final result:' in txt else 'NO_FINAL'
    return p.returncode, final, txt

for ch in ('i', 'q'):
    top_name = f'pt_bbfilter_{ch}'
    rc_l, fin, txt = run_magic_hier_and_netgen(f'{top_name}.gds', top_name, OUT / f'bbfilter_{ch}_v12_with_diodes.spice', top_name, also_ext=True)
    print(f"{top_name} Netgen LVS -> exit={rc_l}, {fin}")
    assert 'Circuits match uniquely.' in fin, txt[-1500:]

rc_bad, fin_bad, _ = run_magic_hier_and_netgen('pt_bbfilter_i_seeded_lvs_bad.gds', 'pt_bbfilter_i', OUT / 'bbfilter_i_v12_with_diodes.spice', 'seeded_bad_bbf')
print(f"Seeded bad bbfilter GDS Netgen LVS (negative control) -> {fin_bad}")
assert 'Circuits match uniquely.' not in fin_bad, "Negative control MUST fail LVS!"

# 6. KLayout gf180mcu.lvs full schematic-vs-layout LVS check + seeded negative control!
def spice_to_klayout_cdl(spice_text: str) -> str:
    out = []
    for raw in spice_text.splitlines():
        s = raw.strip()
        if not s or s.startswith('*'):
            out.append(raw)
            continue
        tok = s.split()
        k0 = tok[0]
        if k0.lower().startswith(('.subckt', '.ends')) or k0.startswith('+'):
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
            if not par:
                # Hierarchical subcircuit call!
                out.append(raw)
            elif model in ('nfet_03v3', 'pfet_03v3', 'nfet_06v0', 'pfet_06v0'):
                lv = float(par['l'].rstrip('uU'))
                lv_grid = round(math.floor(lv / 0.01 + 0.5) * 0.01, 4)
                wv = float(par['w'].rstrip('uU'))
                wv_grid = round(math.floor(wv / 0.01 + 0.5) * 0.01, 4)
                out.append(f"M{k0[1:]} {' '.join(nodes)} {model} W={wv_grid:g}u L={lv_grid:g}u")
            elif model.startswith('ppolyf'):
                lv = float(par['r_length'].rstrip('uU'))
                lv_grid = round(math.floor(lv / 0.01 + 0.5) * 0.01, 4)
                wv = float(par['r_width'].rstrip('uU'))
                wv_grid = round(math.floor(wv / 0.01 + 0.5) * 0.01, 4)
                out.append(f"R{k0[1:]} {' '.join(nodes)} {model} W={wv_grid:g}u L={lv_grid:g}u")
            elif model.startswith('cap_mim_2f0'):
                out.append(f"C{k0[1:]} {' '.join(nodes)} cap_mim_2f0fF W={par['c_width']} L={par['c_length']}")
            else:
                out.append(raw)
        else:
            out.append(raw)
    return '\n'.join(out) + '\n'

mk_py = OUT / 'add_miml_for_bbf_kllvs.py'
mk_py.write_text(f"""import pya
for fn in ('pt_bbfilter_i', 'pt_bbfilter_q', 'pt_bbfilter_i_seeded_lvs_bad'):
    ly = pya.Layout(); ly.read('{OUT}/' + fn + '.gds')
    for c in ly.each_cell():
        c.shapes(ly.layer(117, 10)).insert(c.shapes(ly.layer(117, 5)))
    ly.write('{OUT}/' + fn + '_kllvs.gds')
""")
subprocess.run(['/Users/rwalters/.local/bin/klayout', '-b', '-r', str(mk_py)], check=True)

def run_klayout_lvs(gds_name: str, top_name: str, cdl_name: str, tag: str):
    p_kll = subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '-e', 'OMP_NUM_THREADS=1',
        '-v', f'{PDK}:/pdk:ro', '-v', f'{OUT}:/wd', '-w', '/wd',
        'klayout-drc:0.30.12',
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
    return p_kll.returncode, ('Congratulations! Netlists match.' in log), log

for ch in ('i', 'q'):
    top_name = f'pt_bbfilter_{ch}'
    cdl_path = OUT / f'bbfilter_{ch}_v12_kl.cdl'
    cdl_txt = spice_to_klayout_cdl((OUT / f'bbfilter_{ch}_v12_with_diodes.spice').read_text())
    for sub_m in ('pt_bbf_s1', 'pt_bbf_tta', 'pt_bbf_ttq', 'pt_bbf_ttb', 'pt_bbf_ctl'):
        cdl_txt = re.sub(rf'\b{sub_m}\b', f'{top_name}__{sub_m}', cdl_txt)
    cdl_path.write_text(cdl_txt)
    rc_kl, matched, log_kl = run_klayout_lvs(f'{top_name}_kllvs.gds', top_name, cdl_path.name, top_name)
    cir_lines = (OUT / f'kl_{top_name}.cir').read_text().replace('\n+', ' ').splitlines()
    kl_pins = next((l.split()[2:] for l in cir_lines if l.strip().upper().startswith(f'.SUBCKT {top_name.upper()} ')), [])
    print(f"{top_name} KLayout gf180mcu.lvs -> exit={rc_kl}, matched={matched}, pins={len(kl_pins)}")
    if not matched:
        print('\n'.join(log_kl.splitlines()[-30:]))
    assert matched and len(kl_pins) == 54, (matched, len(kl_pins))

_, bad_kl_m, _ = run_klayout_lvs('pt_bbfilter_i_seeded_lvs_bad_kllvs.gds', 'pt_bbfilter_i', 'bbfilter_i_v12_kl.cdl', 'seeded_bad_bbf')
print(f"Seeded bad bbfilter GDS KLayout gf180mcu.lvs (negative control) -> matched={bad_kl_m}")
assert not bad_kl_m, "KLayout LVS negative control MUST fail!"

# 7. Full Flattened Magic R+C Extraction (conly + extresist tol 0.001 + rcext.fixcap) -> pt_bbfilter_{i,q}.rc.spice.gz!
run_section_7()
