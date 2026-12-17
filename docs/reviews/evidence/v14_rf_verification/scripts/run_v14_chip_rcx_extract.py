#!/usr/bin/env python3
"""Step 2: Clean-Room Magic `8.3.678` R+C Extraction Directly from `pt_rf-v14` & `pt_rf-v12` `pt_chip_top.gds`.

Runs deterministic Magic `8.3.678` extraction inside the approved pinned container
`docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3`
(`--network none`, `OMP_NUM_THREADS=1`, sequential 1 container at a time) + `rcext.fixcap`:

  - `v14_chip_pt_pll_ring.rc.spice.gz` & `v14_chip_pt_pll_ring.conly.spice.gz` (from `pt_rf-v14` `5b72c9cb3799...`)
  - `v12_chip_pt_pll_ring.rc.spice.gz` (from `pt_rf-v12` `841d0635dd87...` for direct chip-extracted R+C A/B)
  - `v14_chip_pt_bbfilter_i.rc.spice.gz` & `v14_chip_pt_bbfilter_q.rc.spice.gz` (from `pt_rf-v14` `5b72c9cb3799...`)
  - `v14_chip_pt_rxmix_i.rc.spice.gz` & `v14_chip_pt_rxmix_q.rc.spice.gz` (from `pt_rf-v14` `5b72c9cb3799...`)
  - `extraction_manifest.json`

All temporary scratch is placed under `$TMPDIR` (`mktemp -d`) and cleaned up on exit.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
RCX_OUT = EVID_DIR / 'chip_extracted_rcx'
REPO = HERE.parents[4]

IIC_IMAGE = 'docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')

STAGE_DIR = Path(os.environ.get('V12_CHIP_STAGE_DIR', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-chip-stage-bxVrPq'))
V14_CHIP_GDS = Path(os.environ.get('V14_UNFILLED_GDS', str(STAGE_DIR / 'pt_rf_v14_unfilled/chip/pt_chip_top.gds')))
V12_CHIP_GDS = Path(os.environ.get('V12_UNFILLED_GDS', str(STAGE_DIR / 'pt_rf_v12_cnv09_unfilled/chip/pt_chip_top.gds')))
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

sys.path.insert(0, str(ANALOG / 'converters'))
from rcext import base, fixcap, joined, netstats, val  # noqa: E402


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def dev_counts(txt: str) -> dict:
    c = collections.Counter()
    for ln in joined(txt):
        s = ln.strip()
        if not s or s[0] in '*.':
            continue
        if s.startswith('D'):
            c['diode'] += 1
        elif s.startswith('X'):
            non_param = [t for t in s.split()[1:] if '=' not in t]
            if non_param:
                c[non_param[-1]] += 1
    return dict(sorted(c.items()))


def relabel_rxmix_quad_probe_nodes(spice_txt: str) -> tuple[str, dict]:
    """Isomorphically relabel V11-topology passive-mixer-quad `x_p.t*` -> `x_p`, `x_n.t*` -> `x_n` (0 added elements)."""
    L = joined(spice_txt)
    quad_xp = []
    quad_xn = []
    for ln in L:
        if ln.startswith('X') and ' nfet_03v3 ' in ln and ' w=5u ' in ln and ' l=0.28u' in ln:
            tok = ln.split()
            d_n, s_n = tok[1], tok[3]
            ends = {d_n, s_n}
            has_rf = any(e == 'rf_p' or e == 'rf_n' or e.startswith(('rf_p.', 'rf_n.')) for e in ends)
            if not has_rf:
                continue
            for e in ends:
                if e == 'x_p' or e.startswith('x_p.'):
                    quad_xp.append(e)
                elif e == 'x_n' or e.startswith('x_n.'):
                    quad_xn.append(e)
    assert len(quad_xp) == 12 and len(quad_xn) == 12, (len(quad_xp), len(quad_xn))

    def _num_suffix(s: str) -> int:
        m = re.search(r'\.t(\d+)$', s)
        return int(m.group(1)) if m else -1

    mapping = {}
    for target, cands in [('x_p', quad_xp), ('x_n', quad_xn)]:
        if re.search(rf'(?<![\w.]){re.escape(target)}(?![\w.])', spice_txt):
            mapping[target] = target
        else:
            chosen = sorted(set(cands), key=_num_suffix)[0]
            mapping[target] = chosen
            spice_txt = re.sub(rf'(?<![\w.]){re.escape(chosen)}(?![\w.])', target, spice_txt)
    return spice_txt, mapping


def identify_pll_key_nets(spice_txt: str) -> dict[str, str]:
    """Identify key internal nets in flattened extracted pt_pll_ring by unique device signatures."""
    fets = []
    for line in joined(spice_txt):
        s = line.strip()
        if not s.startswith('X'):
            continue
        tok = s.split()
        if len(tok) < 6:
            continue
        model = next((t for t in tok[5:] if t in ('nfet_03v3', 'pfet_03v3')), None)
        if not model:
            continue
        params = dict(t.split('=', 1) for t in tok[5:] if '=' in t)
        w = round(val(params.get('w', '0')) * 1e6, 3)
        l = round(val(params.get('l', '0')) * 1e6, 3)
        fets.append({
            'inst': tok[0], 'd': tok[1], 'g': tok[2], 's': tok[3], 'b': tok[4],
            'db': base(tok[1]), 'gb': base(tok[2]), 'sb': base(tok[3]),
            'model': model, 'w': w, 'l': l,
        })

    nets: dict[str, str] = {}
    for f in fets:
        if f['model'] == 'nfet_03v3' and f['w'] == 8.0 and f['l'] == 1.0:
            if {f['db'], f['sb']} == {'VDD', 'ATB_VCTRL'}:
                nets['VFG'] = f['gb']
                nets['VFG_probe'] = f['g']
    for f in fets:
        if f['model'] == 'pfet_03v3' and f['w'] == 1.2 and f['l'] == 8.5:
            other = f['sb'] if f['db'] == nets.get('VFG') else f['db']
            nets['VFP'] = other
            nets['VFP_probe'] = f['s'] if f['db'] == nets.get('VFG') else f['d']
    for f in fets:
        if f['model'] == 'pfet_03v3' and f['w'] == 0.75 and f['l'] == 4.0:
            lk = f['sb'] if f['db'] == 'VDD' else f['db']
            lk_p = f['s'] if f['db'] == 'VDD' else f['d']
            nets['LK'] = lk
            nets['LK_probe'] = lk_p
            nets['PENB'] = f['gb']
            nets['PENB_probe'] = f['g']
    for f in fets:
        if f['model'] == 'nfet_03v3' and f['w'] == 1.0 and f['l'] == 0.28:
            if {f['db'], f['sb']} == {'ATB_VCTRL', 'VSS'}:
                nets['ENB'] = f['gb']
                nets['ENB_probe'] = f['g']
    ps_net = None
    for f in fets:
        if f['model'] == 'nfet_03v3' and f['w'] == 1.0 and f['l'] == 0.28:
            if 'ATB_VCTRL' in (f['db'], f['sb']) and 'VSS' not in (f['db'], f['sb']):
                nets['DN'] = f['gb']
                nets['DN_probe'] = f['g']
        if f['model'] == 'pfet_03v3' and f['w'] == 2.0 and f['l'] == 0.28:
            if 'ATB_VCTRL' in (f['db'], f['sb']) and 'VDD' not in (f['db'], f['sb']):
                nets['UPB'] = f['gb']
                ps_net = f['sb'] if f['db'] == 'ATB_VCTRL' else f['db']
    if ps_net:
        for f in fets:
            if f['model'] == 'pfet_03v3' and f['w'] == 2.0 and f['l'] == 0.28:
                if ps_net in (f['db'], f['sb']) and 'ATB_VCTRL' not in (f['db'], f['sb']) and 'VDD' not in (f['db'], f['sb']):
                    nets['UP'] = f['gb']
                    nets['UP_probe'] = f['g']
    for f in fets:
        if f['model'] == 'nfet_03v3' and f['w'] == 0.5 and f['l'] == 2.0:
            nets['ORUD'] = f['gb']
            nets['ORUD_probe'] = f['g']
    return nets


def pair_coupling_ff(spice_txt: str, net_a: str | None, net_b: str | None) -> float:
    if not net_a or not net_b:
        return 0.0
    target = tuple(sorted((net_a, net_b)))
    tot = 0.0
    for line in joined(spice_txt):
        if not line.startswith('C'):
            continue
        t = line.split()
        a, b = base(t[1]), base(t[2])
        if tuple(sorted((a, b))) == target:
            tot += val(t[3])
    return round(tot * 1e15, 4)


def run_magic_docker(work_dir: Path, tcl_name: str, log_name: str) -> str:
    subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '--entrypoint', '/bin/bash',
        '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD', '-e', 'OMP_NUM_THREADS=1',
        '-v', f'{work_dir}:/work', '-w', '/work',
        IIC_IMAGE, '-c',
        f'(setarch $(uname -m) -R /foss/tools/bin/magic -dnull -noconsole -rcfile /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc {tcl_name} || /foss/tools/bin/magic -dnull -noconsole -rcfile /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc {tcl_name}) > {log_name} 2>&1',
    ], check=True)
    log_txt = (work_dir / log_name).read_text(errors='replace')
    shorts = [ln.strip() for ln in log_txt.splitlines() if 'electrically shorted' in ln.lower()]
    assert not shorts, f'Ports electrically shorted in {work_dir.name}/{tcl_name}: {shorts}'
    return log_txt


def extract_cells_from_chips(wd: Path) -> Path:
    cell_dir = wd / 'chip_cells'
    cell_dir.mkdir(parents=True, exist_ok=True)
    kl_py = wd / 'extract_cells.py'
    kl_py.write_text(f"""import pya
v14 = pya.Layout(); v14.read('{V14_CHIP_GDS}')
v12 = pya.Layout(); v12.read('{V12_CHIP_GDS}')
opts = pya.SaveLayoutOptions()
opts.gds2_write_timestamps = False
for cname in ('pt_pll_ring', 'pt_bbfilter_i', 'pt_bbfilter_q', 'pt_rxmix_i', 'pt_rxmix_q'):
    c14 = v14.cell(cname)
    assert c14 is not None, cname
    c14.write('{cell_dir}/v14_' + cname + '.gds', opts)
c12_pll = v12.cell('pt_pll_ring')
assert c12_pll is not None
c12_pll.write('{cell_dir}/v12_pt_pll_ring.gds', opts)
print('CELL_GDS_WRITE_OK')
""")
    env = os.environ.copy()
    env['OMP_NUM_THREADS'] = '1'
    pr = subprocess.run([KLAYOUT, '-b', '-r', str(kl_py)], capture_output=True, text=True, env=env)
    assert pr.returncode == 0 and 'CELL_GDS_WRITE_OK' in pr.stdout, (pr.stdout + pr.stderr)[-800:]
    return cell_dir


def main() -> None:
    assert V14_CHIP_GDS.is_file(), f'Missing V14 chip GDS: {V14_CHIP_GDS}'
    assert V12_CHIP_GDS.is_file(), f'Missing V12 chip GDS: {V12_CHIP_GDS}'
    RCX_OUT.mkdir(parents=True, exist_ok=True)

    v14_sha = sha256_file(V14_CHIP_GDS)
    v12_sha = sha256_file(V12_CHIP_GDS)
    assert v14_sha == '5b72c9cb379936a4aa27fd344b6d62dbc8a9ef233a6b2405a08905fdaefee7e8', v14_sha
    assert v12_sha == '841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8', v12_sha

    tmp_base = os.environ.get('TMPDIR', '/tmp').rstrip('/')
    with tempfile.TemporaryDirectory(prefix='v14-rf-magic678-rcx-', dir=tmp_base) as td:
        wd = Path(td)
        cell_dir = extract_cells_from_chips(wd)

        # Query exact Magic version inside the pinned container
        mag_ver = subprocess.run([
            'docker', 'run', '--rm', '--network', 'none', '--entrypoint', '/foss/tools/bin/magic',
            IIC_IMAGE, '--version',
        ], capture_output=True, text=True, check=True).stdout.strip()

        manifest = {
            'extractor_container': IIC_IMAGE,
            'magic_version': mag_ver,
            'magic_rcfile': '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
            'source_chip_gds': {
                'pt_rf_v14_unfilled_chip_top_gds': str(V14_CHIP_GDS),
                'pt_rf_v14_unfilled_sha256': v14_sha,
                'pt_rf_v14_filled_sha256': '36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef',
                'pt_rf_v14_pre_art_filled_sha256': 'f7138225e7142e38314e99431033c18d09d839ba3730d6ead3bd19d3b7082e08',
                'pt_rf_v12_cnv09_unfilled_chip_top_gds': str(V12_CHIP_GDS),
                'pt_rf_v12_cnv09_unfilled_sha256': v12_sha,
            },
            'netlists': {},
        }

        # 1. Hierarchical C+CC extraction for v14_chip_pt_pll_ring.conly.spice.gz
        cd_conly = wd / 'v14_pt_pll_ring_hier_conly'
        cd_conly.mkdir(parents=True, exist_ok=True)
        shutil.copy(cell_dir / 'v14_pt_pll_ring.gds', cd_conly / 'in.gds')
        (cd_conly / 'conly.tcl').write_text("""crashbackups stop
drc off
gds read in.gds
load pt_pll_ring
select top cell
extract do capacitance
extract do coupling
extract no resistance
extract all
ext2spice lvs
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
ext2spice -o pt_pll_ring.conly.spice
quit -noprompt
""")
        t0 = time.time()
        run_magic_docker(cd_conly, 'conly.tcl', 'mag.log')
        dt = round(time.time() - t0, 2)
        raw_lines = [ln for ln in (cd_conly / 'pt_pll_ring.conly.spice').read_text().splitlines() if not ln.startswith('*')]
        norm_conly = '* Independent Magic 8.3.678 C+CC extraction from pt_rf-v14 pt_chip_top.gds (pt_pll_ring)\n' + '\n'.join(raw_lines) + '\n'
        gz_conly = gzip.compress(norm_conly.encode(), compresslevel=6, mtime=0)
        out_conly_gz = RCX_OUT / 'v14_chip_pt_pll_ring.conly.spice.gz'
        out_conly_gz.write_bytes(gz_conly)
        manifest['netlists']['v14_pt_pll_ring_conly'] = {
            'file': str(out_conly_gz.relative_to(REPO)),
            'gz_sha256': sha256_bytes(gz_conly),
            'uncompressed_sha256': sha256_bytes(norm_conly.encode()),
            'line_count': len(raw_lines),
            'extract_sec': dt,
        }
        print('MAGIC_678_OK v14_pt_pll_ring_conly:', json.dumps(manifest['netlists']['v14_pt_pll_ring_conly']), flush=True)

        # 2. Full flattened diag R+C + rcext.fixcap for BOTH v14_chip_pt_pll_ring and v12_chip_pt_pll_ring
        pll_ref_ext = ANALOG / 'timing/generated/pll_ring.ext.spice'
        ref_pll_ports = next(
            ln.split()[2:]
            for ln in joined(pll_ref_ext.read_text())
            if ln.lower().startswith('.subckt pt_pll_ring ')
        )

        for ver in ('v14', 'v12'):
            cname = 'pt_pll_ring'
            cd = wd / f'{ver}_{cname}_rc'
            (cd / 'c').mkdir(parents=True, exist_ok=True)
            (cd / 'r').mkdir(parents=True, exist_ok=True)
            shutil.copy(cell_dir / f'{ver}_{cname}.gds', cd / 'c/in.gds')
            shutil.copy(cell_dir / f'{ver}_{cname}.gds', cd / 'r/in.gds')

            common = f"""crashbackups stop
drc off
gds read in.gds
load {cname}
flatten {cname}_flat
load {cname}_flat
select top cell
extract do capacitance
extract do coupling
"""
            tail = """ext2spice lvs
ext2spice hierarchy off
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
"""
            (cd / 'c/conly.tcl').write_text(
                common + 'extract no resistance\nextract all\n' + tail + 'ext2spice -o conly.spice\nquit -noprompt\n'
            )
            (cd / 'r/rc.tcl').write_text(
                common
                + """extract do resistance
extract all
ext2sim labels on
ext2sim
extresist threshold 0
extresist mindelay 0
extresist minresist 0
extresist ignore VSUBS
extresist simplify off
extresist all
"""
                + tail
                + 'ext2spice rthresh 0\next2spice extresist on\next2spice -o full.rc.spice\nquit -noprompt\n'
            )
            t0 = time.time()
            run_magic_docker(cd / 'c', 'conly.tcl', 'conly.log')
            run_magic_docker(cd / 'r', 'rc.tcl', 'rc.log')
            dt = round(time.time() - t0, 2)

            conly_raw = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'c/conly.spice').read_text())
            full_raw = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'r/full.rc.spice').read_text())
            dc_c = dev_counts(conly_raw)
            dc_r = dev_counts(full_raw)
            assert dc_c == dc_r, (ver, cname, dc_c, dc_r)

            fixed, fix_info = fixcap(conly_raw, full_raw)
            L = joined(fixed)
            k_sub = next(i for i, ln in enumerate(L) if ln.lower().startswith(f'.subckt {cname.lower()} '))
            cur_ports = L[k_sub].split()[2:]
            assert sorted(cur_ports) == sorted(ref_pll_ports), (ver, cname, set(cur_ports) ^ set(ref_pll_ports))
            L[k_sub] = f'.subckt {cname} ' + ' '.join(ref_pll_ports)
            rc_txt = '\n'.join(L) + '\n'

            st, gcf = netstats(rc_txt)
            _, gcr = netstats(conly_raw)
            errs = sorted(((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15), reverse=True)
            max_rel_err = round(float(errs[0][0]), 7) if errs else 0.0
            assert max_rel_err < 1e-3, (ver, cname, max_rel_err)

            key_nets = identify_pll_key_nets(rc_txt)
            coupling_ff = {
                'dn_atb_vctrl_ff': pair_coupling_ff(rc_txt, key_nets.get('DN'), 'ATB_VCTRL'),
                'up_atb_vctrl_ff': pair_coupling_ff(rc_txt, key_nets.get('UP'), 'ATB_VCTRL'),
                'lk_atb_vctrl_ff': pair_coupling_ff(rc_txt, key_nets.get('LK'), 'ATB_VCTRL'),
                'enb_atb_vctrl_ff': pair_coupling_ff(rc_txt, key_nets.get('ENB'), 'ATB_VCTRL'),
            }

            clean_lines = [ln for ln in rc_txt.splitlines() if not ln.startswith('*')]
            det_txt = f'* Independent Magic 8.3.678 diag R+C + rcext.fixcap extraction from pt_rf-{ver} pt_chip_top.gds ({cname})\n' + '\n'.join(clean_lines) + '\n'
            gz_bytes = gzip.compress(det_txt.encode(), compresslevel=6, mtime=0)
            out_gz = RCX_OUT / f'{ver}_chip_{cname}.rc.spice.gz'
            out_gz.write_bytes(gz_bytes)

            rec = {
                'file': str(out_gz.relative_to(REPO)),
                'gz_sha256': sha256_bytes(gz_bytes),
                'uncompressed_sha256': sha256_bytes(det_txt.encode()),
                'recipe': 'diag (extresist threshold/mindelay/minresist 0, ignore VSUBS, supplies resisted)',
                'ports_count': len(ref_pll_ports),
                'devices': dc_r,
                'rc_stats': st,
                'fixcap_info': fix_info,
                'max_cap_rel_err': max_rel_err,
                'key_internal_nodes': key_nets,
                'tim39_coupling_ff': coupling_ff,
                'extract_sec': dt,
            }
            manifest['netlists'][f'{ver}_{cname}_rc'] = rec
            print(f'MAGIC_678_OK {ver}_{cname}_rc:', json.dumps(rec), flush=True)

        # 3. Full flattened R+C + rcext.fixcap for v14_chip_pt_bbfilter_{i,q} and v14_chip_pt_rxmix_{i,q}
        ref_port_files = {
            'pt_rxmix_i': ANALOG / 'rf_rx/generated/rxmix_i.ext.spice',
            'pt_rxmix_q': ANALOG / 'rf_rx/generated/rxmix_q.ext.spice',
            'pt_bbfilter_i': ANALOG / 'rf_rx/generated/bbfilter_i.ext.spice',
            'pt_bbfilter_q': ANALOG / 'rf_rx/generated/bbfilter_q.ext.spice',
        }
        v12_rcx_dir = REPO / 'docs/reviews/evidence/v12_rf_verification/chip_extracted_rcx'
        parity_baseline = {
            'pt_bbfilter_i': v12_rcx_dir / 'v12_chip_pt_bbfilter_i.rc.spice.gz',
            'pt_bbfilter_q': v12_rcx_dir / 'v12_chip_pt_bbfilter_q.rc.spice.gz',
            'pt_rxmix_i': v12_rcx_dir / 'v11_chip_pt_rxmix_i.rc.spice.gz',
            'pt_rxmix_q': v12_rcx_dir / 'v11_chip_pt_rxmix_q.rc.spice.gz',
        }

        for cname in ('pt_bbfilter_i', 'pt_bbfilter_q', 'pt_rxmix_i', 'pt_rxmix_q'):
            cd = wd / f'v14_{cname}'
            cd.mkdir(parents=True, exist_ok=True)
            shutil.copy(cell_dir / f'v14_{cname}.gds', cd / 'in.gds')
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
            run_magic_docker(cd, 'rcx.tcl', 'mag.log')
            dt = round(time.time() - t0, 2)

            conly = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'conly.spice').read_text())
            full = re.sub(rf'\b{cname}_flat\b', cname, (cd / 'full.rc.spice').read_text())
            assert not any(k in full for k in ('_dss', ' error', 'ad=-', 'as=-', 'e+06')), cname
            dc_c = dev_counts(conly)
            dc_r = dev_counts(full)
            assert dc_c == dc_r, (cname, dc_c, dc_r)

            fixed, fix_info = fixcap(conly, full)
            ref_ports = next(
                ln.split()[2:]
                for ln in joined(ref_port_files[cname].read_text())
                if ln.lower().startswith(f'.subckt {cname.lower()} ')
            )
            L = joined(fixed)
            k_sub = next(i for i, ln in enumerate(L) if ln.lower().startswith(f'.subckt {cname.lower()} '))
            cur_ports = L[k_sub].split()[2:]
            assert sorted(cur_ports) == sorted(ref_ports), (cname, cur_ports, ref_ports)
            L[k_sub] = f'.subckt {cname} ' + ' '.join(ref_ports)
            rc_txt = '\n'.join(L) + '\n'

            probe_map = {}
            if cname.startswith('pt_rxmix_'):
                rc_txt, probe_map = relabel_rxmix_quad_probe_nodes(rc_txt)

            st, gcf = netstats(rc_txt)
            _, gcr = netstats(conly)
            errs = sorted(
                ((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15 and n not in probe_map),
                reverse=True,
            )
            max_rel_err = round(float(errs[0][0]), 7) if errs else 0.0
            assert max_rel_err < 1e-3, (cname, max_rel_err)

            clean_lines = [ln for ln in rc_txt.splitlines() if not ln.startswith('*')]
            det_txt = f'* Independent Magic 8.3.678 R+C + rcext.fixcap extraction from v14 pt_chip_top.gds ({cname})\n' + '\n'.join(clean_lines) + '\n'
            gz_bytes = gzip.compress(det_txt.encode(), compresslevel=6, mtime=0)
            out_gz = RCX_OUT / f'v14_chip_{cname}.rc.spice.gz'
            out_gz.write_bytes(gz_bytes)

            # Check device & RC equivalence against V12/V11 baseline netlist (prior run had ASLR pointer ordering on extresist)
            base_body = [
                ln for ln in gzip.decompress(parity_baseline[cname].read_bytes()).decode().splitlines()
                if not ln.startswith('*')
            ]
            base_devs = dev_counts('\n'.join(base_body))
            base_st, _ = netstats('\n'.join(base_body))
            assert dc_r == base_devs, (cname, dc_r, base_devs)
            assert st['signal_nets'] == base_st['signal_nets'] and st['nets_with_r'] == base_st['nets_with_r'], (cname, st, base_st)
            assert abs(st['coupling_pf'] - base_st['coupling_pf']) <= 0.002, (cname, st, base_st)
            r_rel_diff = abs(st['r_total_ohm'] - base_st['r_total_ohm']) / max(1.0, base_st['r_total_ohm'])
            assert r_rel_diff < 1e-3, (cname, st, base_st, r_rel_diff)

            rec = {
                'file': str(out_gz.relative_to(REPO)),
                'gz_sha256': sha256_bytes(gz_bytes),
                'uncompressed_sha256': sha256_bytes(det_txt.encode()),
                'devices': dc_r,
                'rc_stats': st,
                'max_cap_rel_err': max_rel_err,
                'probe_node_mapping': probe_map,
                'baseline_netlist_compared': str(parity_baseline[cname].relative_to(REPO)),
                'devices_100pct_exact_match_baseline': True,
                'coupling_pf_exact_match_baseline': st['coupling_pf'] == base_st['coupling_pf'],
                'r_total_rel_diff_vs_aslr_baseline': round(r_rel_diff, 7),
                'extract_sec': dt,
            }
            manifest['netlists'][f'v14_{cname}'] = rec
            print(f'MAGIC_678_OK v14_{cname}:', json.dumps(rec), flush=True)

        man_p = RCX_OUT / 'extraction_manifest.json'
        man_p.write_text(json.dumps(manifest, indent=2) + '\n')
        print(f'WROTE {man_p} (sha256={sha256_file(man_p)})', flush=True)


if __name__ == '__main__':
    main()
