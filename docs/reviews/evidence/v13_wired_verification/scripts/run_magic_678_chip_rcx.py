#!/usr/bin/env python3
"""Independent Second-Person Magic 8.3.678 Chip-Level Extraction (`pt_wired-v13` vs `pt_wired-v11`).

Extracts `pt_slicer`, `pt_pll_ring`, `pt_cdr`, and `pt_ptrim` directly from `pt_wired-v11/pt_chip_top.gds`
and `pt_wired-v13/pt_chip_top.gds` using KLayout + pinned `docker.io/hpretl/iic-osic-tools@sha256:89641950...`
(`Magic 8.3.678`) + `rcext.fixcap` (MANDATE 4a capacitance repair), producing deterministic `.spice.gz`
netlists and `extraction_manifest.json` under `../chip_extracted_rcx/`.
"""
import argparse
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
RCX_OUT = EVID_DIR / 'chip_extracted_rcx'
REPO = HERE.parents[4]

sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/analog/converters'))
from rcext import fixcap, netstats, joined  # noqa: E402

IIC_IMAGE = 'docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'
MAGIC_RC = '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc'
KLAYOUT = os.environ.get('KLAYOUT', shutil.which('klayout') or '/Users/rwalters/.local/bin/klayout')

REF_PORTS = {
    'pt_slicer': REPO / 'projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer.rc.spice',
    'pt_pll_ring': REPO / 'projects/programmable_transceiver_platform/analog/timing/generated/pll_ring.ext.spice',
    'pt_cdr': REPO / 'scratch/v6/wrx01/xk/cdr.rcfix.spice',
    'pt_ptrim': REPO / 'projects/programmable_transceiver_platform/analog/wired_rx/generated/ptrim.ext.spice',
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def get_ref_ports(cname: str) -> list[str]:
    for ln in joined(REF_PORTS[cname].read_text()):
        if ln.lower().startswith(f'.subckt {cname.lower()} '):
            return ln.split()[2:]
    raise RuntimeError(f'Missing .subckt {cname} in {REF_PORTS[cname]}')


def align_ports(spice_txt: str, cname: str, ref_ports: list[str]) -> str:
    L = joined(spice_txt)
    k = next(i for i, ln in enumerate(L) if ln.lower().startswith(f'.subckt {cname.lower()} '))
    cur = L[k].split()[2:]
    assert sorted(cur) == sorted(ref_ports), (cname, sorted(set(cur) ^ set(ref_ports)))
    L[k] = f'.subckt {cname} ' + ' '.join(ref_ports)
    return '\n'.join(L) + '\n'


def run_magic(work_dir: Path, tcl_name: str, log_name: str) -> None:
    subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '--cpus', '1',
        '--memory', '6g', '--memory-swap', '6g',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
        '--entrypoint', '/bin/bash',
        '-v', f'{work_dir}:/work', '-w', '/work',
        IIC_IMAGE, '-c',
        f'/foss/tools/bin/magic -dnull -noconsole -rcfile {MAGIC_RC} {tcl_name} > {log_name} 2>&1',
    ], check=True)
    log_txt = (work_dir / log_name).read_text(errors='replace')
    shorts = [ln.strip() for ln in log_txt.splitlines() if 'electrically shorted' in ln.lower()]
    assert not shorts, (work_dir, tcl_name, shorts)


def extract_cell(cell_gds: Path, ver: str, cname: str, vdd_name: str, do_rc: bool, wd: Path) -> None:
    RCX_OUT.mkdir(parents=True, exist_ok=True)
    ref_ports = get_ref_ports(cname)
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
    cw = wd / f'{ver}_{cname}_c'
    cw.mkdir(parents=True)
    shutil.copy(cell_gds, cw / 'in.gds')
    (cw / 'conly.tcl').write_text(common + 'extract no resistance\nextract all\n' + tail + 'ext2spice -o conly.spice\nquit -noprompt\n')
    run_magic(cw, 'conly.tcl', 'conly.log')

    conly_orig = (cw / 'conly.spice').read_text()
    conly_aligned = align_ports(re.sub(rf'\b{cname}_flat\b', cname, conly_orig), cname, ref_ports)
    conly_clean = [ln for ln in conly_aligned.splitlines() if not ln.startswith('*')]
    conly_det = f'* Independent Magic 8.3.678 flattened C+CC extraction from {ver} pt_chip_top.gds ({cname})\n' + '\n'.join(conly_clean) + '\n'
    (RCX_OUT / f'{ver}_chip_{cname}.conly.spice.gz').write_bytes(gzip.compress(conly_det.encode(), compresslevel=6, mtime=0))

    if not do_rc:
        return

    for mode, sel_block, hdr_note, suffix in [
        (
            'fullrc',
            'extresist threshold 0\nextresist mindelay 0\nextresist minresist 0\nextresist ignore VSUBS\nextresist simplify off\n',
            'R+C (diag threshold=0, supplies resisted)',
            'rc',
        ),
        (
            'sigrc',
            f'extresist tolerance 0.001\nextresist ignore VSS\nextresist ignore {vdd_name}\nextresist ignore VSUBS\nextresist simplify off\n',
            'signal+clock R+C (extresist default threshold, supplies ignored)',
            'sigrc',
        ),
    ]:
        rw = wd / f'{ver}_{cname}_{mode}'
        rw.mkdir(parents=True)
        shutil.copy(cell_gds, rw / 'in.gds')
        (rw / 'rc.tcl').write_text(
            common + f'extract do resistance\nextract all\next2sim labels on\next2sim\n{sel_block}extresist all\n'
            + tail + 'ext2spice rthresh 0\next2spice extresist on\next2spice -o full.rc.spice\nquit -noprompt\n'
        )
        run_magic(rw, 'rc.tcl', 'rc.log')
        full_raw = (rw / 'full.rc.spice').read_text()
        fixed, _ = fixcap(conly_orig, full_raw)
        rc_aligned = align_ports(re.sub(rf'\b{cname}_flat\b', cname, fixed), cname, ref_ports)
        _, gcf = netstats(rc_aligned)
        _, gcr = netstats(conly_aligned)
        errs = sorted(((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15), reverse=True)
        max_rel = float(errs[0][0]) if errs else 0.0
        assert max_rel < 1e-3, (ver, cname, mode, max_rel)
        rc_clean = [ln for ln in rc_aligned.splitlines() if not ln.startswith('*')]
        rc_det = f'* Independent Magic 8.3.678 {hdr_note} + rcext.fixcap from {ver} pt_chip_top.gds ({cname})\n' + '\n'.join(rc_clean) + '\n'
        (RCX_OUT / f'{ver}_chip_{cname}.{suffix}.spice.gz').write_bytes(gzip.compress(rc_det.encode(), compresslevel=6, mtime=0))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--v11-gds', type=Path, required=True)
    ap.add_argument('--v13-gds', type=Path, required=True)
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        cells = wd / 'cells'
        cells.mkdir()
        kl_py = wd / 'export_cells.py'
        kl_py.write_text(f"""import pya
v11 = pya.Layout(); v11.read({repr(str(args.v11_gds))})
v13 = pya.Layout(); v13.read({repr(str(args.v13_gds))})
for cname in ('pt_slicer', 'pt_pll_ring', 'pt_cdr', 'pt_ptrim'):
    v11.cell(cname).write('{cells}/v11_' + cname + '.gds')
    v13.cell(cname).write('{cells}/v13_' + cname + '.gds')
""")
        subprocess.run([KLAYOUT, '-b', '-r', str(kl_py)], env=dict(os.environ, OMP_NUM_THREADS='1'), check=True)
        for ver in ('v11', 'v13'):
            extract_cell(cells / f'{ver}_pt_slicer.gds', ver, 'pt_slicer', 'VDD_WIRE_SW', True, wd)
            extract_cell(cells / f'{ver}_pt_pll_ring.gds', ver, 'pt_pll_ring', 'VDD', False, wd)
        extract_cell(cells / 'v13_pt_cdr.gds', 'v13', 'pt_cdr', 'VDD_PLL_SW', True, wd)
        extract_cell(cells / 'v13_pt_ptrim.gds', 'v13', 'pt_ptrim', 'VDD_WIRE_SW', False, wd)
    print(f'Extracted chip RCX netlists into {RCX_OUT}')


if __name__ == '__main__':
    main()
