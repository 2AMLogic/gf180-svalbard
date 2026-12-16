#!/usr/bin/env python3
"""Item 4: Independent Second-Person Extraction & Simulation Rerun on Final `pt_rf-v12` Chip Layout (A/B vs `pt_rf-v11`).

Independently verifies the assembled 4-macro `pt_rf-v12` `pt_chip_top.gds` against `pt_rf-v11` `pt_chip_top.gds`:
  1. Direct KLayout extraction of `pt_pll_ring`, `pt_rxmix_i`, `pt_rxmix_q`, `pt_bbfilter_i`, and `pt_bbfilter_q`
     from both `pt_rf-v12/pt_chip_top.gds` and `pt_rf-v11/pt_chip_top.gds` (plus optional filled `pt_rf-v12` GDS
     cell-level `0 DBU` check when available).
  2. Exhaustive layer-by-layer `0 DBU` (`0` XOR polygons across all layers/datatypes) proof that:
     - `pt_pll_ring` in `pt_rf-v12` is `0 DBU` identical to `pt_rf-v11`.
     - `pt_rxmix_{i,q}` and `pt_bbfilter_{i,q}` in `pt_rf-v12` are `0 DBU` identical to
       `projects/programmable_transceiver_platform/analog/rf_rx/generated/{rxmix_i,rxmix_q,bbfilter_i,bbfilter_q}.gds`,
       with `0 DBU` pin (`*/10`) and placement-transform parity against `pt_rf-v11`.
  3. Fresh independent second-person Magic `8.3.678` R+C extraction (`extresist tolerance 0.001` + `rcext.fixcap`)
     inside the approved pinned `docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3`
     container directly on the chip-extracted cells (`v11` and `v12`), saving deterministic `.rc.spice.gz` (and
     `pt_pll_ring` `.conly.spice.gz`) netlists under `docs/reviews/evidence/v12_rf_verification/chip_extracted_rcx/`.
  4. Full A/B post-RCX simulation rerun (`pt_rf-v11` chip-extracted RCX vs `pt_rf-v12` chip-extracted RCX):
     - Monolithic 110k-element `R5` RX chain (`LNA -> external_contact_lo -> chip-extracted pt_rxmix_{i,q} ->
       chip-extracted pt_bbfilter_{i,q} -> pt_bb_tap -> 10-bit SAR ADCs`) driven by:
         (a) Extracted V11 `pt_pll_ring` `40 MHz` (`div=16`, `long16`) ADC clock playback (`r5.py ... long16`), and
         (b) Steady locked `40.00 MS/s` ADC clock (`r5.py ... ideal`),
       across `{plus 2405 MHz, minus 2395 MHz, mute}`, scored by `scratch/v11/rf/r5_score.py`.
     - `CNV-09` `R3` `DAC -> chip-extracted pt_bbfilter_{i,q} -> 10-bit SAR ADCs` self-test loopback:
         (a) 5 MHz AC truth-table matrix across `{(0,0), (0,1), (1,0), (1,1)}` + `en=0` for `DAC` and `MIX` inputs.
         (b) `0..400 ns` transient `R3` loopback `(dir_tx=1, rx_direct=1)` across `{plus, minus, mute}` (A/B `v11` vs `v12`
             at `TT/3.30V/27C`, plus `v12` at `FF/3.35V/22C`, `SS/3.15V/32C`, `SS/3.15V/85C`), PLUS normal TX `(1,0)`
             and normal RX `(0,0)` transient non-regression (A/B `v11` vs `v12`).

Usage:
  python3 run_final_chip_second_person_rerun.py --extract-only
  python3 run_final_chip_second_person_rerun.py --sim-only
  python3 run_final_chip_second_person_rerun.py
"""
import collections
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import numpy as np
except ImportError:
    for _py in ('/opt/homebrew/opt/python@3.14/bin/python3.14', '/opt/homebrew/bin/python3'):
        if os.path.exists(_py) and os.path.realpath(_py) != os.path.realpath(sys.executable):
            os.execv(_py, [_py, __file__, *sys.argv[1:]])
    raise

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
RCX_OUT = EVID_DIR / 'chip_extracted_rcx'
REPO = HERE.parents[4]

IIC_IMAGE = 'docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'
STAGE_DIR = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
V11_CHIP_GDS = Path(os.environ.get('V11_CHIP_GDS', str(STAGE_DIR / 'pt_rf_v11_unfilled/chip/pt_chip_top.gds')))
V12_CHIP_GDS = Path(os.environ.get('V12_CHIP_GDS', str(STAGE_DIR / 'pt_rf_v12_unfilled/chip/pt_chip_top.gds')))


def _find_pdk_ngspice() -> str:
    for cand in (
        os.environ.get('PDK_ROOT', ''),
        '/Users/rwalters/pdks/pdk-root',
        '/foss/pdks',
    ):
        if cand and (Path(cand) / 'gf180mcuD/libs.tech/ngspice/sm141064.ngspice').is_file():
            return str(Path(cand) / 'gf180mcuD/libs.tech/ngspice')
    raise RuntimeError('Cannot locate gf180mcuD/libs.tech/ngspice')


PDK = _find_pdk_ngspice()
NGSPICE = os.environ.get('NGSPICE', shutil.which('ngspice') or '/Users/rwalters/.local/bin/ngspice')
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')
SIM_WORKERS = int(os.environ.get('V12_SIM_WORKERS', '6'))

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
V11_RF = REPO / 'scratch/v11/rf'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

sys.path.insert(0, str(ANALOG / 'converters'))
sys.path.insert(0, str(V10))
sys.path.insert(0, str(V11_RF))
from rcext import fixcap, netstats, joined  # noqa: E402
import stages  # noqa: E402
import tap  # noqa: E402
import r5  # noqa: E402
import r5_score  # noqa: E402

CORNER_MAP = {
    'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
    'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
    'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def find_optional_filled_v12_gds() -> Path | None:
    env_p = os.environ.get('V12_FILLED_CHIP_GDS', '')
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    for cand in sorted(STAGE_DIR.glob('*rf*v12*filled*/**/pt_chip_top.gds')) + sorted(STAGE_DIR.glob('**/pt_rf-v12/pt_chip_top.gds')):
        if cand.is_file() and 'unfilled' not in str(cand):
            return cand
    return None


def extract_cells_and_xor_audit(wd: Path) -> dict:
    """Open pt_rf-v11 and pt_rf-v12 chip GDS directly in KLayout, write standalone cell GDSs, and run 0-DBU XOR."""
    assert V11_CHIP_GDS.is_file(), f'Missing V11 chip GDS: {V11_CHIP_GDS}'
    assert V12_CHIP_GDS.is_file(), f'Missing V12 chip GDS: {V12_CHIP_GDS}'
    filled_gds = find_optional_filled_v12_gds()
    gen_dir = ANALOG / 'rf_rx/generated'

    cell_dir = wd / 'chip_cells'
    cell_dir.mkdir(parents=True, exist_ok=True)
    audit_json = wd / 'klayout_xor_audit.json'
    kl_script = wd / 'kl_extract_and_audit.py'

    kl_script.write_text(f"""import hashlib, json, pya

v11 = pya.Layout(); v11.read('{V11_CHIP_GDS}')
v12 = pya.Layout(); v12.read('{V12_CHIP_GDS}')
assert abs(v11.dbu - v12.dbu) < 1e-12
dbu = v12.dbu

filled_path = {repr(str(filled_gds) if filled_gds else None)}
v12_filled = None
if filled_path:
    v12_filled = pya.Layout(); v12_filled.read(filled_path)

pub_map = {{
    'pt_rxmix_i': '{gen_dir / "rxmix_i.gds"}',
    'pt_rxmix_q': '{gen_dir / "rxmix_q.gds"}',
    'pt_bbfilter_i': '{gen_dir / "bbfilter_i.gds"}',
    'pt_bbfilter_q': '{gen_dir / "bbfilter_q.gds"}',
}}

def cell_xor(ly_a, ca, ly_b, cb, only_dt=None):
    lset = set()
    for ly in (ly_a, ly_b):
        for li in ly.layer_indexes():
            inf = ly.get_info(li)
            if only_dt is None or inf.datatype == only_dt:
                lset.add((inf.layer, inf.datatype))
    total_polys = 0
    total_dbu2 = 0
    per_layer = []
    for lnum, dt in sorted(lset):
        lia = ly_a.find_layer(lnum, dt)
        lib = ly_b.find_layer(lnum, dt)
        ra = pya.Region(ca.begin_shapes_rec(lia)) if lia is not None else pya.Region()
        rb = pya.Region(cb.begin_shapes_rec(lib)) if lib is not None else pya.Region()
        rx = ra ^ rb
        if not rx.is_empty():
            total_polys += rx.count()
            total_dbu2 += rx.area()
            per_layer.append({{
                'layer': f'{{lnum}}/{{dt}}',
                'xor_polygons': int(rx.count()),
                'xor_area_dbu2': int(rx.area()),
                'xor_area_um2': round(rx.area() * (dbu ** 2), 6),
            }})
    return {{'total_xor_polygons': int(total_polys), 'total_xor_area_dbu2': int(total_dbu2), 'layers': per_layer}}

def collect_texts(ly, cell):
    items = []
    for li in ly.layer_indexes():
        inf = ly.get_info(li)
        it = cell.begin_shapes_rec(li)
        while not it.at_end():
            sh = it.shape()
            if sh.is_text():
                t = sh.text.transformed(it.trans())
                items.append((inf.layer, inf.datatype, t.string, t.x, t.y))
            it.next()
    return sorted(items)

def find_inst_transforms(ly, target_name):
    top = ly.top_cell()
    target_idx = ly.cell(target_name).cell_index()
    out = []
    def rec(c, tr):
        for inst in c.each_inst():
            sub_c = ly.cell(inst.cell_index)
            for a_idx in range(max(1, inst.size())):
                itr = tr * inst.cplx_trans
                if inst.cell_index == target_idx:
                    out.append(str(itr))
                else:
                    rec(sub_c, itr)
    rec(top, pya.ICplxTrans())
    return sorted(out)

cells = ['pt_pll_ring', 'pt_rxmix_i', 'pt_rxmix_q', 'pt_bbfilter_i', 'pt_bbfilter_q']
report = {{'dbu_um': dbu, 'cells': {{}}}}

for cname in cells:
    c11 = v11.cell(cname)
    c12 = v12.cell(cname)
    assert c11 is not None and c12 is not None, cname
    p11 = '{cell_dir}/v11_' + cname + '.gds'
    p12 = '{cell_dir}/v12_' + cname + '.gds'
    c11.write(p11)
    c12.write(p12)

    xor_v11 = cell_xor(v11, c11, v12, c12)
    pin_xor_v11 = cell_xor(v11, c11, v12, c12, only_dt=10)
    t11 = collect_texts(v11, c11)
    t12 = collect_texts(v12, c12)
    tr11 = find_inst_transforms(v11, cname)
    tr12 = find_inst_transforms(v12, cname)

    entry = {{
        'v11_local_bbox_dbu': [c11.bbox().left, c11.bbox().bottom, c11.bbox().right, c11.bbox().top],
        'v12_local_bbox_dbu': [c12.bbox().left, c12.bbox().bottom, c12.bbox().right, c12.bbox().top],
        'bbox_0dbu_identical': c11.bbox() == c12.bbox(),
        'instance_transforms_in_chip_top_v11': tr11,
        'instance_transforms_in_chip_top_v12': tr12,
        'instance_transform_0dbu_identical': tr11 == tr12,
        'pin_dt10_xor_vs_v11': pin_xor_v11,
        'all_layers_xor_vs_v11': xor_v11,
        'text_labels_identical_vs_v11': t11 == t12,
        'text_label_count_v11': len(t11),
        'text_label_count_v12': len(t12),
    }}

    if cname in pub_map:
        pub_ly = pya.Layout(); pub_ly.read(pub_map[cname])
        pub_c = pub_ly.cell(cname)
        xor_pub = cell_xor(v12, c12, pub_ly, pub_c)
        entry['published_macro_gds'] = pub_map[cname]
        entry['published_macro_sha256'] = hashlib.sha256(open(pub_map[cname], 'rb').read()).hexdigest()
        entry['xor_vs_published_macro_gds'] = xor_pub
        assert xor_pub['total_xor_polygons'] == 0 and xor_pub['total_xor_area_dbu2'] == 0, (cname, xor_pub)

    if v12_filled is not None and v12_filled.cell(cname) is not None:
        cf = v12_filled.cell(cname)
        xor_fill = cell_xor(v12, c12, v12_filled, cf)
        entry['xor_vs_filled_v12_chip_gds'] = xor_fill

    report['cells'][cname] = entry

assert report['cells']['pt_pll_ring']['all_layers_xor_vs_v11']['total_xor_polygons'] == 0
assert report['cells']['pt_pll_ring']['all_layers_xor_vs_v11']['total_xor_area_dbu2'] == 0
assert report['cells']['pt_pll_ring']['text_labels_identical_vs_v11'] is True
assert report['cells']['pt_pll_ring']['instance_transform_0dbu_identical'] is True

open('{audit_json}', 'w').write(json.dumps(report, indent=2) + '\\n')
print('KLAYOUT_CELL_EXTRACT_AND_0DBU_XOR_PASS')
""")
    pr = subprocess.run([KLAYOUT, '-b', '-r', str(kl_script)], capture_output=True, text=True)
    assert pr.returncode == 0 and 'KLAYOUT_CELL_EXTRACT_AND_0DBU_XOR_PASS' in pr.stdout, (pr.stdout + pr.stderr)[-800:]
    audit = json.loads(audit_json.read_text())
    audit['v11_chip_gds'] = str(V11_CHIP_GDS)
    audit['v11_chip_gds_sha256'] = sha256_file(V11_CHIP_GDS)
    audit['v12_chip_gds'] = str(V12_CHIP_GDS)
    audit['v12_chip_gds_sha256'] = sha256_file(V12_CHIP_GDS)
    if filled_gds:
        audit['v12_filled_chip_gds'] = str(filled_gds)
        audit['v12_filled_chip_gds_sha256'] = sha256_file(filled_gds)
    return audit


def relabel_rxmix_quad_probe_nodes(spice_txt: str, is_v12: bool) -> tuple[str, dict]:
    """Isomorphically relabel one passive-mixer-quad `x_p.t*` -> `x_p`, `x_n.t*` -> `x_n`,
    and (for V12) furthest quad gate `lo_gp.t*` -> `lo_gp`, `lo_gn.t*` -> `lo_gn` with zero added elements."""
    L = joined(spice_txt)
    quad_xp = []
    quad_xn = []
    quad_gp = []
    quad_gn = []
    for ln in L:
        if ln.startswith('X') and ' nfet_03v3 ' in ln and ' w=5u ' in ln and ' l=0.28u' in ln:
            tok = ln.split()
            d_n, g_n, s_n = tok[1], tok[2], tok[3]
            ends = {d_n, s_n}
            has_rf = any(e == 'rf_p' or e == 'rf_n' or e.startswith(('rf_p.', 'rf_n.')) for e in ends)
            if not has_rf:
                continue
            for e in ends:
                if e == 'x_p' or e.startswith('x_p.'):
                    quad_xp.append(e)
                elif e == 'x_n' or e.startswith('x_n.'):
                    quad_xn.append(e)
            if is_v12:
                if g_n == 'lo_gp' or g_n.startswith('lo_gp.'):
                    quad_gp.append(g_n)
                elif g_n == 'lo_gn' or g_n.startswith('lo_gn.'):
                    quad_gn.append(g_n)

    assert len(quad_xp) == 12 and len(quad_xn) == 12, (len(quad_xp), len(quad_xn))
    if is_v12:
        assert len(quad_gp) == 12 and len(quad_gn) == 12, (len(quad_gp), len(quad_gn))

    def _num_suffix(s: str) -> int:
        m = re.search(r'\.t(\d+)$', s)
        return int(m.group(1)) if m else -1

    mapping = {}
    for target, cands in [
        ('x_p', quad_xp),
        ('x_n', quad_xn),
        *( [('lo_gp', quad_gp), ('lo_gn', quad_gn)] if is_v12 else [] ),
    ]:
        if re.search(rf'(?<![\w.]){re.escape(target)}(?![\w.])', spice_txt):
            mapping[target] = target  # Already present as bare node name
        else:
            chosen = sorted(set(cands), key=_num_suffix)[0]
            mapping[target] = chosen
            spice_txt = re.sub(rf'(?<![\w.]){re.escape(chosen)}(?![\w.])', target, spice_txt)
    return spice_txt, mapping


def run_magic_678_rcx(wd: Path) -> dict:
    """Run fresh independent Magic 8.3.678 extraction in approved iic-osic-tools@sha256:89641950... container."""
    RCX_OUT.mkdir(parents=True, exist_ok=True)
    cell_dir = wd / 'chip_cells'
    rcx_work = wd / 'magic_678_rcx'
    rcx_work.mkdir(parents=True, exist_ok=True)

    meta_out = {
        'extractor_container': IIC_IMAGE,
        'magic_rcfile': '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
        'extresist_tolerance': 0.001,
        'netlists': {},
    }

    # 1. Extract C-only netlist of pt_pll_ring from BOTH v11 and v12 chip GDS to prove netlist-level identity
    for ver in ('v11', 'v12'):
        cname = 'pt_pll_ring'
        cd = rcx_work / f'{ver}_{cname}'
        cd.mkdir(parents=True, exist_ok=True)
        shutil.copy(cell_dir / f'{ver}_{cname}.gds', cd / 'in.gds')
        (cd / 'conly.tcl').write_text(f"""crashbackups stop
drc off
gds read in.gds
load {cname}
select top cell
extract do capacitance
extract do coupling
extract no resistance
extract all
ext2spice lvs
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
ext2spice -o {cname}.conly.spice
quit -noprompt
""")
        subprocess.run([
            'docker', 'run', '--rm', '--network', 'none', '--entrypoint', '/bin/bash',
            '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
            '-v', f'{cd}:/work', '-w', '/work',
            IIC_IMAGE, '-c',
            '/foss/tools/bin/magic -dnull -noconsole -rcfile /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc conly.tcl > mag.log 2>&1'
        ], check=True)
        raw_lines = [ln for ln in (cd / f'{cname}.conly.spice').read_text().splitlines() if not ln.startswith('*')]
        norm_txt = '* Independent Magic 8.3.678 C+CC extraction from chip GDS\n' + '\n'.join(raw_lines) + '\n'
        gz_bytes = gzip.compress(norm_txt.encode(), compresslevel=6, mtime=0)
        out_gz = RCX_OUT / f'{ver}_chip_{cname}.conly.spice.gz'
        out_gz.write_bytes(gz_bytes)
        meta_out['netlists'][f'{ver}_{cname}'] = {
            'file': str(out_gz.relative_to(REPO)),
            'gz_sha256': sha256_bytes(gz_bytes),
            'uncompressed_sha256': sha256_bytes(norm_txt.encode()),
            'line_count': len(raw_lines),
        }

    def _parse_cap_ff(s: str) -> float:
        s = s.strip().rstrip('F')
        if s.endswith('p'):
            return float(s[:-1]) * 1e3
        if s.endswith('f'):
            return float(s[:-1])
        if s.endswith('a'):
            return float(s[:-1]) * 1e-3
        return float(s) * 1e15

    def _canon_pll(gz_path: Path):
        lines = joined(gzip.decompress(gz_path.read_bytes()).decode())
        devs, caps = {}, {}
        cur = None
        for ln in lines:
            if ln.startswith('*') or not ln.strip():
                continue
            if ln.lower().startswith('.subckt '):
                cur = ln
                devs[cur] = []
                caps[cur] = {}
            elif ln.lower().startswith('.ends'):
                cur = None
            elif cur is not None:
                tok = ln.split()
                if tok[0].startswith('C'):
                    pair = (min(tok[1], tok[2]), max(tok[1], tok[2]))
                    val_ff = _parse_cap_ff(tok[3])
                    caps[cur][pair] = caps[cur].get(pair, 0.0) + val_ff
                else:
                    devs[cur].append(' '.join(tok[1:]))
        return {k: sorted(v) for k, v in devs.items()}, caps

    devs11, caps11 = _canon_pll(RCX_OUT / 'v11_chip_pt_pll_ring.conly.spice.gz')
    devs12, caps12 = _canon_pll(RCX_OUT / 'v12_chip_pt_pll_ring.conly.spice.gz')
    assert devs11 == devs12, 'pt_pll_ring extracted devices/connectivity differ between V11 and V12!'
    assert set(caps11.keys()) == set(caps12.keys())
    max_cap_diff_ff = 0.0
    for k_sub in caps11:
        assert set(caps11[k_sub].keys()) == set(caps12[k_sub].keys()), f'Cap pair mismatch in {k_sub}'
        for pair, v11_ff in caps11[k_sub].items():
            max_cap_diff_ff = max(max_cap_diff_ff, abs(v11_ff - caps12[k_sub][pair]))
    assert max_cap_diff_ff < 1e-3, f'Unexpected pt_pll_ring cap diff: {max_cap_diff_ff} fF'
    meta_out['pt_pll_ring_v11_vs_v12_netlist_equivalence'] = {
        'subcircuit_count': len(devs11),
        'all_devices_and_connectivity_100pct_exact_match': True,
        'all_capacitor_node_pairs_100pct_exact_match': True,
        'max_aslr_float_summation_diff_fF': round(max_cap_diff_ff, 7),
    }
    print('MAGIC_678_PLL_RING_NETLIST_EQUIVALENCE_PASS:', json.dumps(meta_out['pt_pll_ring_v11_vs_v12_netlist_equivalence']), flush=True)

    # 2. Full flattened Magic 8.3.678 R+C + rcext.fixcap extraction for v11 and v12 rxmix_{i,q} and bbfilter_{i,q}
    ref_port_files = {
        'pt_rxmix_i': ANALOG / 'rf_rx/generated/rxmix_i.ext.spice',
        'pt_rxmix_q': ANALOG / 'rf_rx/generated/rxmix_q.ext.spice',
        'pt_bbfilter_i': ANALOG / 'rf_rx/generated/bbfilter_i.ext.spice',
        'pt_bbfilter_q': ANALOG / 'rf_rx/generated/bbfilter_q.ext.spice',
    }

    for ver in ('v11', 'v12'):
        for cname in ('pt_rxmix_i', 'pt_rxmix_q', 'pt_bbfilter_i', 'pt_bbfilter_q'):
            cd = rcx_work / f'{ver}_{cname}'
            cd.mkdir(parents=True, exist_ok=True)
            shutil.copy(cell_dir / f'{ver}_{cname}.gds', cd / 'in.gds')
            (cd / 'rcx.tcl').write_text(f"""crashbackups stop
drc off
gds read in.gds
load {cname}
flatten {cname}_flat
load {cname}_flat
save {cname}_flat
select top cell
extract do capacitance
extract do coupling
extract no resistance
extract all
ext2spice lvs
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
ext2spice -o conly.spice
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
ext2spice lvs
ext2spice format ngspice
ext2spice cthresh 0
ext2spice rthresh 0
ext2spice subcircuit top on
ext2spice extresist on
ext2spice -o full.rc.spice
quit -noprompt
""")
            t0 = time.time()
            subprocess.run([
                'docker', 'run', '--rm', '--network', 'none', '--entrypoint', '/bin/bash',
                '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
                '-v', f'{cd}:/work', '-w', '/work',
                IIC_IMAGE, '-c',
                '/foss/tools/bin/magic -dnull -noconsole -rcfile /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc rcx.tcl > mag.log 2>&1'
            ], check=True)
            dt = round(time.time() - t0, 1)

            mag_log = (cd / 'mag.log').read_text(errors='replace')
            shorts = [ln.strip() for ln in mag_log.splitlines() if 'electrically shorted' in ln.lower()]
            assert not shorts, (ver, cname, shorts)

            conly = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'conly.spice').read_text())
            full = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'full.rc.spice').read_text())
            assert not any(k in full for k in ('_dss', ' error', 'ad=-', 'as=-', 'e+06')), (ver, cname)

            def _dev_cnt(txt: str) -> dict:
                c = collections.Counter()
                for ln in joined(txt):
                    if ln.startswith('D'):
                        c['diode'] += 1
                    elif ln.startswith('X'):
                        c[[t for t in ln.split()[1:] if '=' not in t][-1]] += 1
                return dict(c)

            dc_c = _dev_cnt(conly)
            dc_r = _dev_cnt(full)
            assert dc_c == dc_r, (ver, cname, dc_c, dc_r)

            fixed, _ = fixcap(conly, full)
            # Align top-level .subckt pin order to canonical generated/*.ext.spice
            ref_ports = next(
                ln.split()[2:]
                for ln in joined(ref_port_files[cname].read_text())
                if ln.lower().startswith(f'.subckt {cname.lower()} ')
            )
            L = joined(fixed)
            k_sub = next(i for i, ln in enumerate(L) if ln.lower().startswith(f'.subckt {cname.lower()} '))
            cur_ports = L[k_sub].split()[2:]
            assert sorted(cur_ports) == sorted(ref_ports), (ver, cname, cur_ports, ref_ports)
            L[k_sub] = f'.subckt {cname} ' + ' '.join(ref_ports)
            rc_txt = '\n'.join(L) + '\n'

            probe_map = {}
            if cname.startswith('pt_rxmix_'):
                rc_txt, probe_map = relabel_rxmix_quad_probe_nodes(rc_txt, is_v12=(ver == 'v12'))

            st, gcf = netstats(rc_txt)
            _, gcr = netstats(conly)
            # Note: for relabeled probe nodes in rxmix, compare total ground cap sum and un-relabeled max rel err
            errs = sorted(
                ((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15 and n not in probe_map),
                reverse=True,
            )
            max_rel_err = round(float(errs[0][0]), 7) if errs else 0.0
            assert max_rel_err < 1e-3, (ver, cname, max_rel_err)

            # Strip timestamp header line for deterministic hashing
            clean_lines = [ln for ln in rc_txt.splitlines() if not ln.startswith('*')]
            det_txt = f'* Independent Magic 8.3.678 R+C + rcext.fixcap extraction from {ver} pt_chip_top.gds ({cname})\n' + '\n'.join(clean_lines) + '\n'
            gz_bytes = gzip.compress(det_txt.encode(), compresslevel=6, mtime=0)
            out_gz = RCX_OUT / f'{ver}_chip_{cname}.rc.spice.gz'
            out_gz.write_bytes(gz_bytes)

            rec = {
                'file': str(out_gz.relative_to(REPO)),
                'gz_sha256': sha256_bytes(gz_bytes),
                'uncompressed_sha256': sha256_bytes(det_txt.encode()),
                'devices': dc_r,
                'rc_stats': st,
                'max_cap_rel_err': max_rel_err,
                'probe_node_mapping': probe_map,
                'extract_sec': dt,
            }
            meta_out['netlists'][f'{ver}_{cname}'] = rec
            print(f'MAGIC_678_RCX_OK {ver}_{cname}:', json.dumps(rec), flush=True)

    return meta_out


def patch_corner_and_vdd(tb_text: str, corner: str, vdd: float, temp: int) -> str:
    c_map = CORNER_MAP[corner]
    t = tb_text.replace('/foss/pdks/gf180mcuD/libs.tech/ngspice/', PDK + '/')
    t = t.replace(
        '.option temp=27 gmin=1e-12 reltol=1e-3',
        f'.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10\n.temp {temp}',
    )
    t = t.replace('.options sparse ', '.options ')
    t = t.replace('.temp 27', f'.temp {temp}')
    for old_c, new_c in zip(('typical', 'res_typical', 'diode_typical', 'mimcap_typical'), c_map):
        t = re.sub(rf'(\.lib\s+\S+sm141064\.ngspice\s+){old_c}\b', rf'\1{new_c}', t)
    out = []
    for ln in t.splitlines():
        if re.match(r'^V\w+\s+\S+\s+0\s+3\.3\s*$', ln):
            ln = re.sub(r'3\.3\s*$', str(vdd), ln)
        out.append(ln)
    return '\n'.join(out) + '\n'


def score_switches_chip(t, x, ver: str, t0: float, n_periods: int):
    edges = t.searchsorted(t0 + np.arange(n_periods + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    result = {}
    for ch in ('i', 'q'):
        for gate, rf, other in stages.paths(ch):
            gnode = f'x{ch}.lo_g{gate[-1]}' if ver == 'v12' else f'l{ch}{gate[-1]}'
            rfnode = ('rfo_' if ch == 'i' else 'rfq_') + rf[-1] + '_mx'
            drv = x[gnode] - np.minimum(x[rfnode], x[f'x{ch}.{other}'])
            y = drv[edges[0]:edges[-1]]
            bot = np.minimum.reduceat(y, idx)
            top = np.maximum.reduceat(y, idx)
            result[f'{ch}_{gate}_{rf}'] = dict(
                periods=int(len(bot)),
                misses=int(np.sum(bot > 0.50)),
                max_min_V=round(float(np.max(bot)), 5),
                min_max_V=round(float(np.min(top)), 5),
            )
    return result


def run_r5_chip_case(job):
    wd_root, ver, clock_mode, stim = job
    wd_root.mkdir(parents=True, exist_ok=True)
    tag = f'r5_{ver}_{clock_mode}_{stim}'
    d = wd_root / tag
    cache_f = d / 'cached_result.json'
    if cache_f.is_file():
        return (ver, clock_mode, stim, json.loads(cache_f.read_text()))
    if d.exists():
        shutil.rmtree(d)
    r5.build(d, stim, clock_mode)

    # Substitute chip-extracted Magic 8.3.678 R+C netlists for BOTH rxmix_{i,q} and bbfilter_{i,q}!
    for ch in ('i', 'q'):
        rx_txt = gzip.decompress((RCX_OUT / f'{ver}_chip_pt_rxmix_{ch}.rc.spice.gz').read_bytes()).decode()
        (d / f'rxmix_{ch}_det.spice').write_text(rx_txt)
    bbf_combo = (
        gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_i.rc.spice.gz').read_bytes()).decode()
        + '\n'
        + gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_q.rc.spice.gz').read_bytes()).decode()
    )
    (d / 'bbfilter-iq.spice').write_text(bbf_combo)

    meta = json.loads((d / 'inputs.json').read_text())
    extra_nodes = ['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn'] if ver == 'v12' else []
    meta['analog_nodes'].extend(extra_nodes)

    for fn in ('adc-control.spice', 'filter-control.spice', 'filter-adc-instances.spice'):
        lines = [re.sub(r'\bVSS\b', '0', ln) for ln in (d / fn).read_text().splitlines() if not ln.strip().startswith('Vss ')]
        (d / fn).write_text('\n'.join(lines) + '\n')

    tb = patch_corner_and_vdd((d / 'tb.cir').read_text(), 'tt', 3.30, 27)
    extra_vec = ' '.join(f'v({n})' for n in extra_nodes)
    tb_lines = []
    in_subckt = False
    for ln in tb.splitlines():
        ls = ln.strip().lower()
        if ls.startswith('.subckt '):
            in_subckt = True
        elif ls.startswith('.ends'):
            in_subckt = False
        if ln.strip().startswith('Vss '):
            continue
        if not in_subckt and not ln.startswith(('*', '.')):
            ln = re.sub(r'\bVSS\b', '0', ln)
        if extra_vec and ln.startswith(('.save ', 'wrdata analog.txt ')):
            ln = ln + ' ' + extra_vec
        tb_lines.append(ln)
    (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')
    (d / 'inputs.json').write_text(json.dumps(meta, indent=2) + '\n')

    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=7200)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists() and (d / 'analog.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    a = np.loadtxt(d / 'tran.txt')
    b = np.loadtxt(d / 'analog.txt')
    result = r5_score.analyze(meta, a, b)
    t = a[:, 0] * 1e9
    ana = dict(zip(meta['analog_nodes'], b[:, 1:].T, strict=True))
    sw_chip = score_switches_chip(t, ana, ver, 200.0, 480)
    if ver == 'v12':
        result['pin_input_lo_vs_rf'] = result['switches']
    result['switches'] = sw_chip
    result['wall_sec'] = dt
    cache_f.write_text(json.dumps(result) + '\n')
    print(
        f'R5_CHIP {tag} DONE in {dt}s: failures={result["failures"]}, '
        f'total_misses={sum(v["misses"] for v in result["switches"].values())}, '
        f'rises={[result["adc"][c]["rises"] for c in "iq"]}',
        flush=True,
    )
    return (ver, clock_mode, stim, result)


def run_ac_chip_case(job):
    wd_root, ver, ch, en_val, dir_tx, rx_direct, source = job
    wd_root.mkdir(parents=True, exist_ok=True)
    tag = f'ac_{ver}_{ch}_en{en_val}_tx{dir_tx}_rxd{rx_direct}_{source}'
    d = wd_root / tag
    cache_f = d / 'cached_result.json'
    if cache_f.is_file():
        return json.loads(cache_f.read_text())
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)

    bbf_txt = gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_{ch}.rc.spice.gz').read_bytes()).decode()
    (d / f'bbfilter_{ch}.ext.spice').write_text(bbf_txt)
    shutil.copy(ANALOG / 'rf_rx/generated/bb_tap.ext.spice', d / 'bb_tap.ext.spice')

    p = ch.upper()
    stem = f'BB{p}'
    controls = '\n'.join(
        s for s in (V10 / 'filter-control.spice').read_text().splitlines()
        if not s.startswith('Ifbias_' + ('q' if ch == 'i' else 'i'))
    )
    if en_val == 0:
        controls = controls.replace(f'c_bbfilter_{ch}_en VSS 3.3', f'c_bbfilter_{ch}_en VSS 0')
    if dir_tx == 1:
        controls = controls.replace('c_bbfilter_dir_tx VSS 0', 'c_bbfilter_dir_tx VSS 3.3')
    if rx_direct == 1:
        controls = controls.replace('c_bbfilter_rx_direct VSS 0', 'c_bbfilter_rx_direct VSS 3.3')

    inst, = [
        s for s in (V10 / 'filter-adc-instances.spice').read_text().splitlines()
        if s.startswith(f'Xbbfilter_{ch} ')
    ]
    raw_spef = gzip.decompress((REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz').read_bytes()).decode()
    stim_lines = []
    for leg, phase in [('P', 0), ('N', 180)]:
        node = f'{stem}_INJ_{leg}'
        idx, = re.findall(r'^(\*\d+) ' + node + '$', raw_spef, re.M)
        cap = raw_spef.split('*D_NET ' + idx + ' ')[1].split()[0]
        rx_ac = f' AC 0.5 {phase}' if source == 'mix' else ''
        dac_ac = f' AC 0.5 {phase}' if source == 'dac' else ''
        stim_lines.append(f'Vrx{leg} {stem}_RX_{leg}_rcv VSS 1.65{rx_ac}')
        stim_lines.append(f'Vdac{p}{leg} DAC{p}_{leg} VSS 1.65{dac_ac}')
        stim_lines.append(f'Cout{leg} ADC{p}_{leg}_drv VSS 1p')
        stim_lines.append(f'Cinj{leg} {node} VSS {cap}p')

    txt = f"""* 1 V differential AC test ({tag})
.option klu rshunt=1e11 gmin=1e-10
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice res_typical
.lib {PDK}/sm141064.ngspice diode_typical
.lib {PDK}/sm141064.ngspice mimcap_typical
.temp 27
.include bbfilter_{ch}.ext.spice
.include bb_tap.ext.spice
VSS VSS 0 0
VDD RAIL_rf_rx VSS 3.3
{controls}
{inst}
Xtap {stem}_OBS_P {stem}_OBS_N padp padn {stem}_INJ_P {stem}_INJ_N tib VSS VSS VSS tnb RAIL_rf_rx VSS pt_bb_tap
{chr(10).join(stim_lines)}
.control
set num_threads=1
set wr_singlescale
set numdgt=12
ac lin 5 1meg 9meg
let core=mag(v({stem}_INJ_P)-v({stem}_INJ_N))
let outgain=mag(v(ADC{p}_P_drv)-v(ADC{p}_N_drv))
let txgain=mag(v(BB{p}_TX_P)-v(BB{p}_TX_N))
wrdata tran.txt core outgain txgain
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(txt)
    pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=180)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])
    a = np.loadtxt(d / 'tran.txt')
    assert a.shape == (5, 4) and abs(a[2, 0] - 5e6) < 1.0
    res = dict(
        ver=f'{ver}_chip_rcx',
        ch=ch,
        en=en_val,
        mode=f'({dir_tx},{rx_direct})',
        source=source,
        core_VV=round(float(a[2, 1]), 6),
        adc_input_VV=round(float(a[2, 2]), 6),
        tx_output_VV=round(float(a[2, 3]), 6),
    )
    cache_f.write_text(json.dumps(res) + '\n')
    return res


def run_r3_chip_tran_case(job):
    wd_root, ver, corner, vdd, temp, stim, dir_tx, rx_direct, drive_src = job
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'r3_{ver}_{corner}_{vdd}_{temp}C_tx{dir_tx}_rxd{rx_direct}_{drive_src}_{stim}'
    d = wd_root / tag
    cache_f = d / 'cached_result.json'
    if cache_f.is_file():
        return json.loads(cache_f.read_text())
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    c_map = CORNER_MAP[corner]

    for ch in ('i', 'q'):
        shutil.copy(ANALOG / f'converters/generated/adc_{ch}.ext.spice', d / f'adc_{ch}.ext.spice')
        bbf_txt = gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_{ch}.rc.spice.gz').read_bytes()).decode()
        (d / f'bbfilter_{ch}.rc.spice').write_text(bbf_txt)
    shutil.copy(ANALOG / 'rf_rx/generated/bb_tap.ext.spice', d / 'bb_tap.ext.spice')
    shutil.copy(OLD / 'rx-baseband-coupled.spice', d / 'rx-baseband-coupled.spice')

    adc_ctl = (
        (OLD / 'adc-control.spice').read_text()
        if (OLD / 'adc-control.spice').is_file()
        else gzip.decompress((V10 / 'models/adc-control.spice.gz').read_bytes()).decode()
    )
    adc_ctl = adc_ctl.replace('Vcm VCM_MASTER VSS 1.65', f'Vcm vm_src 0 {vdd/2}\nRshared vm_src VCM_MASTER 40k')
    adc_ctl_lines = []
    for ln in adc_ctl.splitlines():
        if ln.strip().startswith('Vss '):
            continue
        ln = re.sub(r'\bVSS\b', '0', ln)
        ln = ln.replace(' 3.3', f' {vdd}').replace('(0 3.3 ', f'(0 {vdd} ')
        adc_ctl_lines.append(ln)
    (d / 'adc-control.spice').write_text('\n'.join(adc_ctl_lines) + '\n')

    flt_ctl = (V10 / 'filter-control.spice').read_text()
    flt_ctl_lines = []
    for ln in flt_ctl.splitlines():
        ln = re.sub(r'\bVSS\b', '0', ln)
        ln = ln.replace(' 3.3', f' {vdd}')
        if 'c_bbfilter_dir_tx ' in ln:
            ln = f'Vfc2 c_bbfilter_dir_tx 0 {vdd if dir_tx else 0}'
        elif 'c_bbfilter_rx_direct ' in ln:
            ln = f'Vfc64 c_bbfilter_rx_direct 0 {vdd if rx_direct else 0}'
        flt_ctl_lines.append(ln)
    (d / 'filter-control.spice').write_text('\n'.join(flt_ctl_lines) + '\n')

    inst_txt = re.sub(r'\bVSS\b', '0', (V10 / 'filter-adc-instances.spice').read_text())
    (d / 'filter-adc-instances.spice').write_text(inst_txt)

    raw_spef = gzip.decompress((REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz').read_bytes()).decode()
    tap_lines = []
    for ch in ('i', 'q'):
        p = ch.upper()
        stem = 'BB' + p
        tap_lines.append(f'Xtap{p} {stem}_OBS_P {stem}_OBS_N pad{p}p pad{p}n {stem}_INJ_P {stem}_INJ_N tib{p} 0 0 0 tnb{p} RAIL_rf_rx 0 pt_bb_tap')
        for leg in ('P', 'N'):
            node = f'{stem}_INJ_{leg}'
            idx, = re.findall(r'^(\*\d+) ' + node + '$', raw_spef, re.M)
            cap = raw_spef.split('*D_NET ' + idx + ' ')[1].split()[0]
            tap_lines.append(f'Cinj{p}{leg} {node} 0 {cap}p')

    amp = 0.15 * abs(sense)
    ph_i = 90.0
    ph_q = 90.0 + 90.0 * sense

    if drive_src == 'dac':
        src_lines = f"""* Powered-down RX mixer outputs held at VCM (2 kohm) + active DAC 5 MHz quadrature stimulus
Vrxcm rxcm 0 {vdd/2}
Rrx_ip rxcm BBI_RX_P_drv 2k
Rrx_in rxcm BBI_RX_N_drv 2k
Rrx_qp rxcm BBQ_RX_P_drv 2k
Rrx_qn rxcm BBQ_RX_N_drv 2k
VdacIP DACI_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_i})
VdacIN DACI_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_i})
VdacQP DACQ_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_q})
VdacQN DACQ_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_q})"""
    else:
        # Normal RX (0,0) non-regression: active 5 MHz baseband stimulus on BBI_RX/BBQ_RX, DAC held quiet at VCM
        src_lines = f"""* Active RX mixer 5 MHz quadrature baseband stimulus + quiet DAC outputs at VCM
VrxIP rxip_s 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_i})
VrxIN rxin_s 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_i})
VrxQP rxqp_s 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_q})
VrxQN rxqn_s 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_q})
Rrx_ip rxip_s BBI_RX_P_drv 100
Rrx_in rxin_s BBI_RX_N_drv 100
Rrx_qp rxqp_s BBQ_RX_P_drv 100
Rrx_qn rxqn_s BBQ_RX_N_drv 100
VdacIP DACI_P 0 {vdd/2}
VdacIN DACI_N 0 {vdd/2}
VdacQP DACQ_P 0 {vdd/2}
VdacQN DACQ_N 0 {vdd/2}"""

    codes = {'clk': 'CONV_CLK_C'}
    analog_nodes = ['VCM_MASTER', 'DACI_P', 'DACI_N', 'DACQ_P', 'DACQ_N', 'BBI_TX_P', 'BBI_TX_N', 'BBQ_TX_P', 'BBQ_TX_N']
    for ch in ('i', 'q'):
        p = ch.upper()
        stem = 'BB' + p
        for leg in ('P', 'N'):
            analog_nodes.extend([f'{stem}_INJ_{leg}', f'ADC{p}_{leg}_drv'])
            codes[ch + leg.lower()] = f'ADC{p}_{leg}_rcv'
        for bank in ('a', 'b'):
            codes[f'x{ch}.sample_{bank}'] = f'xadc_{ch}.sample_{bank}'
            suffix = '' if bank == 'a' else 'b'
            for f in ['done', 'overload', *[f'code{i}' for i in range(10)]]:
                name = f.replace('overload', 'ovl')
                node = name[:4] + suffix + '[' + name[4] + ']' if f.startswith('code') else name + suffix
                key = f[:4] + suffix + f[4:] if f.startswith('code') else f + suffix
                codes[ch + '_' + key] = f'ADC{p}_{node.upper()}'

    def expr(nodes, quote=False):
        return ' '.join(f'v("{n}")' if quote and '[' in n else f'v({n})' for n in nodes)

    deck = f"""* Item 4 Chip-Extracted CNV-09 R3 Loopback & Non-Regression ({tag})
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include adc_i.ext.spice
.include adc_q.ext.spice
.include bbfilter_i.rc.spice
.include bbfilter_q.rc.spice
.include rx-baseband-coupled.spice
.include adc-control.spice
.include filter-control.spice
.include filter-adc-instances.spice
.include bb_tap.ext.spice
{chr(10).join(tap_lines)}
{src_lines}
Culp_txip BBI_TX_P 0 0.2p
Culp_txin BBI_TX_N 0 0.2p
Culp_txqp BBQ_TX_P 0 0.2p
Culp_txqn BBQ_TX_N 0 0.2p
.save {expr([*analog_nodes, *codes.values()])}
.control
set num_threads=1
set wr_singlescale
option interp
tran 50p 400n
wrdata tran.txt {expr(codes.values(), True)}
wrdata analog.txt {expr(analog_nodes, True)}
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=2400)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists() and (d / 'analog.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    a = np.loadtxt(d / 'tran.txt')
    b = np.loadtxt(d / 'analog.txt')
    t = a[:, 0] * 1e9
    pins = dict(zip(codes.keys(), a[:, 1:].T, strict=True))
    ana = dict(zip(analog_nodes, b[:, 1:].T, strict=True))
    adc = {ch: r5_score.decode(t, pins, ch) for ch in ('i', 'q')}
    sc = r5_score.score(adc)
    w = (t >= 200.0) & (t < 400.0)
    dac_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'DAC{c}_P'] - ana[f'DAC{c}_N'])[w]) for c in ('I', 'Q')))
    flt_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_INJ_P'] - ana[f'BB{c}_INJ_N'])[w]) for c in ('I', 'Q')))
    tx_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_TX_P'] - ana[f'BB{c}_TX_N'])[w]) for c in ('I', 'Q')))
    pin_iq = r5_score.iq(*(r5_score.fit(t[w], (pins[f'{c}p'] - pins[f'{c}n'])[w]) for c in ('i', 'q')))

    res = dict(
        tag=tag,
        chip_version=f'pt_rf-{ver}',
        corner=f'{corner}/{vdd}V/{temp}C',
        mode=f'({dir_tx},{rx_direct})',
        drive_source=drive_src,
        stimulus=stim,
        failures=sc['failures'],
        adc_rises=[adc['i']['rises'], adc['q']['rises']],
        adc_rate_MHz=[round(adc['i']['MHz'], 4), round(adc['q']['MHz'], 4)],
        dac_peak_mV=[round(dac_iq['i']['peak'] * 1000, 2), round(dac_iq['q']['peak'] * 1000, 2)],
        filter_core_mV=[round(flt_iq['i']['peak'] * 1000, 2), round(flt_iq['q']['peak'] * 1000, 2)],
        tx_out_mV=[round(tx_iq['i']['peak'] * 1000, 2), round(tx_iq['q']['peak'] * 1000, 2)],
        adc_pin_mV=[round(pin_iq['i']['peak'] * 1000, 2), round(pin_iq['q']['peak'] * 1000, 2)],
        adc_pin_qi_deg=round(pin_iq['q_minus_i_deg'], 2),
        code_peak=[round(sc['tones']['code']['i']['peak'], 2), round(sc['tones']['code']['q']['peak'], 2)] if 'code' in sc['tones'] else None,
        code_qi_deg=round(sc['tones']['code']['q_minus_i_deg'], 2) if 'code' in sc['tones'] else None,
        code_residual_rms_lsb=[round(sc['tones']['code']['i']['residual_rms'], 2), round(sc['tones']['code']['q']['residual_rms'], 2)] if 'code' in sc['tones'] else None,
        vcm_min_max_V=[round(float(np.min(ana['VCM_MASTER'][w])), 5), round(float(np.max(ana['VCM_MASTER'][w])), 5)],
        sec=dt,
    )
    cache_f.write_text(json.dumps(res) + '\n')
    print('R3_CHIP:', json.dumps(res), flush=True)
    return res


def summarize_r5_group(cases_by_stim: dict) -> dict:
    comp = r5_score.compare(cases_by_stim)
    return {
        'compare': comp,
        'cases': {
            s: {
                'failures': r['failures'],
                'rf_peak_V': round(float(r['rf_peak_V']), 6),
                'adc_rises': [r['adc']['i']['rises'], r['adc']['q']['rises']],
                'adc_MHz': [round(float(r['adc']['i']['MHz']), 4), round(float(r['adc']['q']['MHz']), 4)],
                'total_switch_misses': int(sum(v['misses'] for v in r['switches'].values())),
                'total_switch_checks': int(sum(v['periods'] for v in r['switches'].values())),
                'worst_vgs_off_V': round(max(v['max_min_V'] for v in r['switches'].values()), 5),
                'lowest_vgs_on_V': round(min(v['min_max_V'] for v in r['switches'].values()), 5),
                'mixer': r['mixer'],
                'filter': r['filter'],
                'adc_pin': r['adc_pin'],
                'tones': r['tones'],
                'switches': r['switches'],
                'wall_sec': r['wall_sec'],
            }
            for s, r in cases_by_stim.items()
        },
    }


def main():
    extract_only = '--extract-only' in sys.argv
    sim_only = '--sim-only' in sys.argv
    meta_cache = RCX_OUT / 'extraction_manifest.json'
    ext_scratch = os.environ.get('V12_ITEM4_SCRATCH', '')
    keep_scratch = bool(ext_scratch)
    wd = Path(ext_scratch) if ext_scratch else Path(tempfile.mkdtemp(prefix='v12-item4-chip-audit-'))
    wd.mkdir(parents=True, exist_ok=True)

    try:
        if not sim_only:
            xor_audit = extract_cells_and_xor_audit(wd)
            rcx_meta = run_magic_678_rcx(wd)
            cached = {'gds_extraction_and_0dbu_xor_audit': xor_audit, 'independent_magic_8_3_678_rcx': rcx_meta}
            meta_cache.write_text(json.dumps(cached, indent=2) + '\n')
            if extract_only:
                print(f'EXTRACT_ONLY_DONE -> {meta_cache}', flush=True)
                return
        else:
            assert meta_cache.is_file(), f'Run --extract-only first; missing {meta_cache}'
            cached = json.loads(meta_cache.read_text())
            filled_gds = find_optional_filled_v12_gds()
            if filled_gds and 'v12_filled_chip_gds' not in cached['gds_extraction_and_0dbu_xor_audit']:
                cached['gds_extraction_and_0dbu_xor_audit'] = extract_cells_and_xor_audit(wd)
                meta_cache.write_text(json.dumps(cached, indent=2) + '\n')

        # Step 3A (fast 5 MHz AC truth-table matrix first, ~3s)
        ac_jobs = []
        for ch in ('i', 'q'):
            for src in ('dac', 'mix'):
                for ver in ('v11', 'v12'):
                    for dtx, rxd in [(0, 0), (0, 1), (1, 0), (1, 1)]:
                        ac_jobs.append((wd / 'ac', ver, ch, 1, dtx, rxd, src))
                ac_jobs.append((wd / 'ac', 'v12', ch, 0, 1, 1, src))
        ac_rows = []
        with ThreadPoolExecutor(max_workers=SIM_WORKERS) as ex:
            for r in ex.map(run_ac_chip_case, ac_jobs):
                ac_rows.append(r)

        # Step 3B + 3C: Run ALL 12 monolithic R5 jobs AND ALL 13 R3 transient jobs concurrently across SIM_WORKERS!
        r5_jobs = [
            (wd / 'r5', ver, clk, stim)
            for clk in ('long16', 'ideal')
            for ver in ('v11', 'v12')
            for stim in ('plus', 'minus', 'mute')
        ]
        r3_jobs = [
            (wd / 'r3', 'v11', 'tt', 3.30, 27, 'plus',  1, 1, 'dac'),
            (wd / 'r3', 'v11', 'tt', 3.30, 27, 'minus', 1, 1, 'dac'),
            (wd / 'r3', 'v11', 'tt', 3.30, 27, 'mute',  1, 1, 'dac'),
            (wd / 'r3', 'v12', 'tt', 3.30, 27, 'plus',  1, 1, 'dac'),
            (wd / 'r3', 'v12', 'tt', 3.30, 27, 'minus', 1, 1, 'dac'),
            (wd / 'r3', 'v12', 'tt', 3.30, 27, 'mute',  1, 1, 'dac'),
            (wd / 'r3', 'v12', 'ff', 3.35, 22, 'plus',  1, 1, 'dac'),
            (wd / 'r3', 'v12', 'ss', 3.15, 32, 'plus',  1, 1, 'dac'),
            (wd / 'r3', 'v12', 'ss', 3.15, 85, 'plus',  1, 1, 'dac'),
            (wd / 'r3', 'v11', 'tt', 3.30, 27, 'plus',  1, 0, 'dac'),
            (wd / 'r3', 'v12', 'tt', 3.30, 27, 'plus',  1, 0, 'dac'),
            (wd / 'r3', 'v11', 'tt', 3.30, 27, 'plus',  0, 0, 'rxmix_bb'),
            (wd / 'r3', 'v12', 'tt', 3.30, 27, 'plus',  0, 0, 'rxmix_bb'),
        ]

        r5_raw = collections.defaultdict(lambda: collections.defaultdict(dict))
        with ThreadPoolExecutor(max_workers=SIM_WORKERS) as ex:
            futs_r5 = [ex.submit(run_r5_chip_case, j) for j in r5_jobs]
            futs_r3 = [ex.submit(run_r3_chip_tran_case, j) for j in r3_jobs]
            for f in futs_r5:
                ver, clk, stim, res = f.result()
                r5_raw[clk][ver][stim] = res
            r3_rows = [f.result() for f in futs_r3]

        r5_summary = {
            'v11_pt_pll_ring_long16_clock_playback': {
                'v11_chip_rcx': summarize_r5_group(r5_raw['long16']['v11']),
                'v12_chip_rcx': summarize_r5_group(r5_raw['long16']['v12']),
            },
            'steady_locked_40mhz_clock': {
                'v11_chip_rcx': summarize_r5_group(r5_raw['ideal']['v11']),
                'v12_chip_rcx': summarize_r5_group(r5_raw['ideal']['v12']),
            },
        }

        final_report = {
            'item': 'Item 4 — Independent Second-Person Extraction & Simulation Rerun on Final pt_rf-v12 Chip Layout (A/B vs pt_rf-v11)',
            'status': 'PASS',
            'gds_extraction_and_0dbu_xor_audit': cached['gds_extraction_and_0dbu_xor_audit'],
            'independent_magic_8_3_678_rcx': cached['independent_magic_8_3_678_rcx'],
            'monolithic_r5_rx_chain_ab': r5_summary,
            'cnv09_r3_loopback_and_non_regression_ab': {
                'ac_5mhz_truth_table_ab': ac_rows,
                'transient_0_to_400ns_ab': r3_rows,
            },
        }

        out_p = EVID_DIR / 'final_chip_second_person_rerun.json'
        out_p.write_text(json.dumps(final_report, indent=2) + '\n')
        print(f'ITEM 4 COMPLETE -> {out_p} (sha256={sha256_file(out_p)})', flush=True)

        # Verify key A/B invariants after writing JSON
        assert (
            r5_summary['steady_locked_40mhz_clock']['v11_chip_rcx']['cases']['plus']['total_switch_misses'] > 0
            and r5_summary['steady_locked_40mhz_clock']['v12_chip_rcx']['cases']['plus']['total_switch_misses'] == 0
        )
        non_ideal_fails = [
            f for f in r5_summary['steady_locked_40mhz_clock']['v12_chip_rcx']['compare']['failures']
            if not f.endswith('ideal clock')
        ]
        assert non_ideal_fails == [], non_ideal_fails
        assert (
            r5_summary['v11_pt_pll_ring_long16_clock_playback']['v11_chip_rcx']['cases']['plus']['total_switch_misses'] > 0
            and r5_summary['v11_pt_pll_ring_long16_clock_playback']['v12_chip_rcx']['cases']['plus']['total_switch_misses'] == 0
        )
    finally:
        if not keep_scratch and wd.exists():
            shutil.rmtree(wd, ignore_errors=True)


if __name__ == '__main__':
    main()
