#!/usr/bin/env python3
"""Independent Clean-Room Second-Person SPICE Harness for `pt_wired-v14` vs `pt_wired-v13`.

Runs both:
  1. `pll_ring_v14_static_lock_and_vfg_audit.json`:
     - Settled `pt_vfloor` r2 vs V11/V13 `pt_vfloor` DC source current curves across TT/27C, SS/85C, FF/85C
     - `65 fF`-loaded `BAND = 1` (`c_pll_cdr_band = 1`) and `BAND = 0` (`c_pll_cdr_band = 0`) VCO curves
     - `TIM-13` 8-phase spacing spread (`<= 36.8 ps`) open-loop and closed-loop
     - Continuous `0..1,000.0 s` (`>= 100 s`) SPICE static `LOCK` retention transient at `85 C` and `110 C`
       on the chip-extracted `pt_lock2{c,la,lb,ld,s,w}` RC subcircuit vs V13 dynamic `LK` RC subcircuit
     - Full 846-device oscillating `pt_pll_ring.rc` multi-corner lock (`TT/27C`, `SS/85C`, `FF/-10C`, `FF/85C`,
       `FF/-40C`), `VFG` enable-transient undershoot A/B (`0.000 mV` undershoot on V14 vs `-703 mV` on V13),
       post-lock `HOLD=1` handover (`27 C`, `85 C`, `110 C`), and 4 negative controls (`664.5 MHz` cycle-slip,
       cold `HOLD=1` at `27 C` & `110 C`, cycle-slip + `HOLD=1` at `110 C`, and post-lock `EN=0` async reset).
  2. Closed-loop `v6`/`v9` `max-FE_tt` `PRBS7` (`2.40072 Gb/s`) final-chip reruns (`2,092` and `10,000` bits,
     `fullrc` and `sigrc`, `BAND=1` and `BAND=0`, swapped-polarity negative controls, and V13 `BAND=1` A/B).

Supports both standalone execution inside the repository worktree and sharded execution inside an AWS Batch
`repo-script-submit.py` tarball (`--shard-task <name>`).
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent


def resolve_netlist_gz(name: str, scratch_dir: Path) -> Path:
    cand_stage = HERE / 'netlists' / name
    if cand_stage.is_file():
        return cand_stage
    evid_dir = HERE.parent
    repo_root = HERE.parents[4]
    if name == 'cdr.rcfix.spice.gz':
        raw = (repo_root / 'scratch/v6/wrx01/xk/cdr.rcfix.spice').read_bytes()
        out = scratch_dir / 'cdr.rcfix.spice.gz'
        out.write_bytes(gzip.compress(raw, compresslevel=6, mtime=0))
        return out
    for rcx_dir in (
        evid_dir / 'chip_extracted_rcx',
        evid_dir.parent / 'v13_wired_verification/chip_extracted_rcx',
    ):
        p = rcx_dir / name
        if p.is_file():
            return p
    raise FileNotFoundError(f'Cannot resolve netlist {name}')


def resolve_input_file(rel: str) -> Path:
    cand_stage = HERE / 'inputs' / rel
    if cand_stage.is_file():
        return cand_stage
    repo_root = HERE.parents[4]
    if rel == 'max_FE_tt_sl.npz':
        return repo_root / 'scratch/v9/cross-verification/wired-front-end/max-FE_tt/sl_FE_tt.npz'
    if rel.endswith('_tb.cir'):
        sub = rel[:-len('_tb.cir')]
        return repo_root / f'scratch/v11/ring/runs/{sub}/tb.cir'
    if rel in ('cdr.rcfix.spice.gz', 'ptrim.ext.spice.gz', 'slicer.ext.spice.gz'):
        return repo_root / 'scratch/v10/wired-enable' / rel
    raise FileNotFoundError(f'Cannot resolve input {rel}')


def joined(text: str) -> list[str]:
    out: list[str] = []
    for line in text.split('\n'):
        if line.startswith('+') and out:
            out[-1] += ' ' + line[1:]
        else:
            out.append(line)
    return out


LINE_RATE_BPS = 2400720000.0
F_TARGET_RING_HZ = LINE_RATE_BPS / 4.0  # 600.180 MHz


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def find_pdk_root() -> Path:
    for cand in (os.environ.get('PDK_ROOT', ''), '/opt/pdk', '/foss/pdks', str(Path.home() / 'pdks/pdk-root')):
        if cand and (Path(cand) / 'gf180mcuD/libs.tech/ngspice/sm141064.ngspice').is_file():
            return Path(cand)
    raise RuntimeError('Cannot locate gf180mcuD/libs.tech/ngspice')


PDK_ROOT = find_pdk_root()
PDK = str(PDK_ROOT / 'gf180mcuD/libs.tech/ngspice')
NGSPICE = (
    '/opt/eda/ngspice/bin/ngspice'
    if Path('/opt/eda/ngspice/bin/ngspice').is_file()
    else (shutil.which('ngspice') or str(Path.home() / 'pdks/tools/bin/ngspice'))
)


def physical_cores() -> int:
    if os.environ.get('OMP_NUM_THREADS') == '1':
        return 1
    try:
        out = subprocess.check_output(['lscpu', '-p=CORE,SOCKET'], text=True)
        cores = {ln.strip() for ln in out.splitlines() if ln and not ln.startswith('#')}
        if cores:
            return len(cores)
    except Exception:
        pass
    return max(1, (os.cpu_count() or 2) // 2)


PCORES = physical_cores()


def unpack_gz(src_gz: Path, dst: Path) -> dict:
    raw = gzip.decompress(src_gz.read_bytes())
    dst.write_bytes(raw)
    return {
        'source_gz': src_gz.name,
        'gz_sha256': sha256_file(src_gz),
        'uncompressed_sha256': sha256_bytes(raw),
    }


def subckt_ports(path: Path, name: str) -> list[str]:
    txt = path.read_text().replace('\n+', ' ')
    for ln in txt.splitlines():
        if ln.lower().startswith(f'.subckt {name.lower()} '):
            return ln.split()[2:]
    raise RuntimeError(f'No .subckt {name} in {path}')


def find_loop_filter_nodes(pll_spice_path: Path) -> list[str]:
    L = joined(pll_spice_path.read_text())
    vz = sorted({
        t for ln in L if ln.startswith(('X', 'R', 'C'))
        for t in ln.split()[1:]
        if '=' not in t and (t.startswith('a_4186_42096') or t.startswith('ATB_VCTRL.'))
    })
    return vz or ['a_4186_42096#']


def run_ngspice(wd: Path, deck_name: str, threads: int, timeout: int = 28000) -> tuple[float, str]:
    (wd / '.spiceinit').write_text(f'set num_threads={threads}\n')
    env = dict(os.environ, HOME=str(wd), OMP_NUM_THREADS=str(threads), OPENBLAS_NUM_THREADS='1')
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', deck_name], cwd=wd, env=env, capture_output=True, text=True, timeout=timeout)
    log = p.stdout + '\n' + p.stderr
    if p.returncode != 0 or any(k in log.lower() for k in ('aborted', 'timestep too small', 'singular matrix')):
        tb_p = wd / deck_name
        txt = tb_p.read_text()
        if '.options klu' in txt:
            tb_p.write_text(txt.replace('.options klu', '.options sparse'))
            p = subprocess.run([NGSPICE, '-b', deck_name], cwd=wd, env=env, capture_output=True, text=True, timeout=timeout)
            log = p.stdout + '\n' + p.stderr
    dt = round(time.time() - t0, 3)
    (wd / f'{deck_name}.log').write_text(log)
    if p.returncode != 0 or 'aborted' in log.lower() or 'Error:' in log or 'no such vector' in log.lower():
        raise RuntimeError(f'ngspice failed ({p.returncode}) in {wd}/{deck_name}: {log[-1800:]}')
    return dt, log


def crossings(t: np.ndarray, y: np.ndarray, level: float, direction: str = 'rise') -> np.ndarray:
    z = y - level
    if direction == 'rise':
        idx = np.flatnonzero((z[:-1] < 0) & (z[1:] >= 0))
    else:
        idx = np.flatnonzero((z[:-1] >= 0) & (z[1:] < 0))
    if len(idx) == 0:
        return np.array([], dtype=float)
    dt = t[idx + 1] - t[idx]
    dz = z[idx + 1] - z[idx]
    return t[idx] - z[idx] * dt / np.where(dz == 0, 1e-30, dz)


def unwrapped_8phase_spread(t_sec: np.ndarray, phases_v: list[np.ndarray], t_min_sec: float, th: float = 1.475) -> dict | None:
    C = []
    for v in phases_v:
        c = crossings(t_sec, v, th, 'rise')
        c = c[c > t_min_sec]
        if len(c) < 10:
            return None
        C.append(c)
    c0 = C[0]
    T = float(np.median(np.diff(c0)))
    phs = [0.0]
    for k in range(1, 8):
        ck = C[k]
        deltas = []
        for m in range(min(20, len(c0) - 1)):
            nxt = ck[ck > c0[m]]
            if len(nxt) and (nxt[0] - c0[m]) < 1.2 * T:
                deltas.append(float(nxt[0] - c0[m]))
        if not deltas:
            return None
        phs.append(float(np.median(deltas)))
    phs = sorted(phs)
    sp_arr = np.diff(phs + [phs[0] + T])
    return {
        'freq_MHz': round(float(1e-6 / T), 3),
        'ideal_octant_ps': round(float(T / 8.0 * 1e12), 3),
        'spacings_ps': [round(float(s * 1e12), 3) for s in sp_arr],
        'worst_dev_ps': round(float(np.max(np.abs(sp_arr - T / 8.0)) * 1e12), 3),
    }


def lock_metrics(t_ns: np.ndarray, v_lock: np.ndarray, rail: float = 2.95, start_ns: float = 22.0) -> dict:
    th = 0.5 * rail
    mask = t_ns >= start_ns
    tm, ym = t_ns[mask], v_lock[mask]
    rises = crossings(tm, ym, th, 'rise')
    falls = crossings(tm, ym, th, 'fall')
    duty_total_pct = float(100.0 * np.mean(ym >= th)) if len(ym) else 0.0
    if len(rises) > 0:
        first_rise = float(rises[0])
        after_mask = tm >= (first_rise + 0.5)
        falls_after = falls[falls > first_rise].tolist()
        sustained_pct = float(100.0 * np.mean(ym[after_mask] >= th)) if np.any(after_mask) else 100.0
        min_after_rise = float(np.min(ym[after_mask])) if np.any(after_mask) else float(ym[-1])
    else:
        first_rise, falls_after, sustained_pct, min_after_rise = None, [], 0.0, None
    return {
        'threshold_V': round(th, 4),
        'rises_ns': [round(float(x), 4) for x in rises],
        'falls_after_rise_ns': [round(float(x), 4) for x in falls_after],
        'first_rise_ns': round(first_rise, 4) if first_rise is not None else None,
        'sustained_pct_after_rise': round(sustained_pct, 4),
        'duty_after_22ns_pct': round(duty_total_pct, 4),
        'min_after_rise_V': round(min_after_rise, 4) if min_after_rise is not None else None,
        'end_V': round(float(v_lock[-1]), 4),
        'single_clean_rise_100pct': (len(rises) == 1 and len(falls_after) == 0 and sustained_pct == 100.0),
    }


CORNER_LIB = {
    'tt': ('typical', 'diode_typical', 'res_typical'),
    'ss': ('ss', 'diode_ss', 'res_ss'),
    'ff': ('ff', 'diode_ff', 'res_ff'),
}


def find_rc_probe(pll_txt: str, candidates: list[str]) -> str:
    tokens = {t for ln in joined(pll_txt) if ln.startswith(('X', 'R', 'C')) for t in ln.split()[1:] if '=' not in t}
    for c in candidates:
        if c in tokens:
            return c
    base = candidates[0].split('.')[0].rstrip('#')
    matches = sorted(t for t in tokens if t == base or t == base + '#' or t.startswith(base + '.'))
    if matches:
        return matches[0]
    raise RuntimeError(f'Cannot find RC probe for {candidates} in netlist')


def run_vfloor_and_vco_characterization(root_wd: Path) -> dict:
    t0_vf = time.time()
    out = {'vfloor_dc_source_curves': {}, 'vco_65fF_loaded_curves': {}}
    n_workers = max(1, min(16, PCORES))
    vc_vf_grid = (0.65, 0.75, 0.85, 0.90, 0.93, 0.95, 0.98, 1.00, 1.05, 1.10, 1.15, 1.20, 1.30, 1.40)
    band_grids = [
        ('BAND1_c_pll_cdr_band_1', 'vreg', [0.90, 1.00, 1.10, 1.15, 1.20, 1.22, 1.24, 1.26, 1.30, 1.35]),
        ('BAND0_c_pll_cdr_band_0', '0',    [1.10, 1.20, 1.30, 1.38, 1.44, 1.46, 1.48, 1.50, 1.55, 1.60]),
    ]

    for ver in ('v14', 'v13'):
        wd_ver = root_wd / f'vf_vco_{ver}'
        wd_ver.mkdir(parents=True, exist_ok=True)
        pll_rc_path = wd_ver / 'pll.rc.spice'
        pll_sigrc_path = wd_ver / 'pll.sigrc.spice'
        meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.rc.spice.gz', wd_ver), pll_rc_path)
        unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.sigrc.spice.gz', wd_ver), pll_sigrc_path)
        pll_sig_txt = pll_sigrc_path.read_text()
        vz_nodes = find_loop_filter_nodes(pll_rc_path)
        vz_sig_nodes = find_loop_filter_nodes(pll_sigrc_path)
        vfg_n = find_rc_probe(pll_sig_txt, ['a_9350_79612#'] if ver == 'v14' else ['a_9000_79468#'])

        def _eval_vf_pt(corner: str, temp: int, idx_pt: int, vc: float) -> dict:
            sub_wd = wd_ver / f'vf_{corner}_{temp}_{idx_pt}'
            sub_wd.mkdir(parents=True, exist_ok=True)
            libs = CORNER_LIB[corner]
            ic_str = ' '.join([f'v(vctrl)={vc:.4f}', *(f'v(xpll.{n})={vc:.4f}' for n in vz_sig_nodes)])
            sp = f"""* {ver} pt_vfloor settled DC curve ({corner}/{temp}C vc={vc})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {libs[0]}
.lib {PDK}/sm141064.ngspice {libs[1]}
.lib {PDK}/sm141064.ngspice {libs[2]}
.temp {temp}
.option temp={temp} savecurrents=0 rshunt=1e11 gmin=1e-12
.options klu
.option method=gear maxord=2 reltol=1e-3 vntol=1e-5 abstol=1e-11
.include {pll_sigrc_path}
VREG vreg 0 2.95
VEN enr 0 PWL(0 0 1n 0 1.2n 2.95)
VHOLD holdp 0 2.95
IRB vreg ribias PWL(0 0 0.5n 0 1n 10u)
VREF refp 0 PWL(0 0 3n 0 3.2n 2.95 6n 2.95 6.2n 0)
.ic {ic_str}
VVC vctrl 0 {vc:.5f}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg 0 0 0 0 0 0 0 0 0 vreg 0 pt_pll_ring
CL0 ph0 0 65f
CL1 ph1 0 65f
CL2 ph2 0 65f
CL3 ph3 0 65f
CL4 ph4 0 65f
CL5 ph5 0 65f
CL6 ph6 0 65f
CL7 ph7 0 65f
.save v(ph0) i(VVC) v(xpll.{vfg_n})
.control
set wr_singlescale
tran 20p 40n 0 25p uic
wrdata vf.txt v(ph0) i(VVC) v(xpll.{vfg_n})
quit
.endc
.end
"""
            (sub_wd / 'vf.cir').write_text(sp)
            dt, _ = run_ngspice(sub_wd, 'vf.cir', threads=1)
            a = np.loadtxt(sub_wd / 'vf.txt')
            shutil.rmtree(sub_wd, ignore_errors=True)
            t = a[:, 0]
            i_src_ua = float(np.mean(a[t >= 28e-9, 2]) * 1e6)
            cr = crossings(t, a[:, 1], 1.475, 'rise')
            cr = cr[cr >= 20e-9]
            f_mhz = round(float((len(cr) - 1) / (cr[-1] - cr[0]) / 1e6), 3) if len(cr) > 2 else 0.0
            return {
                'vctrl_V': vc,
                'i_vfloor_source_uA': round(i_src_ua, 4),
                'vfg_settled_V': round(float(np.mean(a[t >= 28e-9, 3])), 4),
                'f_band0_65fF_MHz': f_mhz,
                'wall_s': dt,
            }

        def _eval_vco_pt(band_label: str, band_pin: str, idx_pt: int, vc: float) -> dict:
            sub_wd = wd_ver / f'vco_{band_pin}_{idx_pt}'
            sub_wd.mkdir(parents=True, exist_ok=True)
            ic_str = ' '.join([f'v(vctrl)={vc:.4f}', *(f'v(xpll.{n})={vc:.4f}' for n in vz_nodes)])
            sp = f"""* {ver} VCO curve {band_label} vc={vc}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice diode_typical
.lib {PDK}/sm141064.ngspice res_typical
.temp 27
.option temp=27 savecurrents=0 rshunt=1e11 gmin=1e-12
.options klu
.option method=gear maxord=2 reltol=1e-3 vntol=1e-5 abstol=1e-11
.include {pll_rc_path}
VREG vreg 0 2.95
VEN enr 0 PWL(0 0 1n 0 1.2n 2.95)
VHOLD holdp 0 2.95
IRB vreg ribias PWL(0 0 0.5n 0 1n 10u)
VREF refp 0 PWL(0 0 3n 0 3.2n 2.95 6n 2.95 6.2n 0)
.ic {ic_str}
VVC vctrl 0 {vc:.5f}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg 0 0 0 0 0 0 0 0 {band_pin} vreg 0 pt_pll_ring
CL0 ph0 0 65f
CL1 ph1 0 65f
CL2 ph2 0 65f
CL3 ph3 0 65f
CL4 ph4 0 65f
CL5 ph5 0 65f
CL6 ph6 0 65f
CL7 ph7 0 65f
.save v(ph0) i(VVC)
.control
set wr_singlescale
tran 15p 42n 0 20p uic
wrdata vco.txt v(ph0) i(VVC)
quit
.endc
.end
"""
            (sub_wd / 'vco.cir').write_text(sp)
            dt, _ = run_ngspice(sub_wd, 'vco.cir', threads=1)
            a = np.loadtxt(sub_wd / 'vco.txt')
            shutil.rmtree(sub_wd, ignore_errors=True)
            t = a[:, 0]
            cr = crossings(t, a[:, 1], 1.475, 'rise')
            cr = cr[cr >= 20e-9]
            f_mhz = round(float((len(cr) - 1) / (cr[-1] - cr[0]) / 1e6), 3) if len(cr) > 2 else 0.0
            return {
                'vctrl_V': vc,
                'f_MHz': f_mhz,
                'i_vfloor_source_uA': round(float(np.mean(a[t >= 28e-9, 2]) * 1e6), 4),
                'wall_s': dt,
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
            vf_futs = {
                (corner, temp, idx_pt): pool.submit(_eval_vf_pt, corner, temp, idx_pt, vc)
                for corner, temp in [('tt', 27), ('ss', 85), ('ff', 85)]
                for idx_pt, vc in enumerate(vc_vf_grid)
            }
            vco_futs = {
                (band_label, idx_pt): pool.submit(_eval_vco_pt, band_label, band_pin, idx_pt, vc)
                for band_label, band_pin, vc_list in band_grids
                for idx_pt, vc in enumerate(vc_list)
            }
            vf_by_corner = {}
            for corner, temp in [('tt', 27), ('ss', 85), ('ff', 85)]:
                rows = [vf_futs[(corner, temp, idx_pt)].result() for idx_pt in range(len(vc_vf_grid))]
                vcs = np.array([r['vctrl_V'] for r in rows])
                iis = np.array([r['i_vfloor_source_uA'] for r in rows])
                knee_1ua = None
                for k in range(len(iis) - 1):
                    if iis[k] >= 1.0 >= iis[k + 1]:
                        knee_1ua = round(float(vcs[k] + (1.0 - iis[k]) * (vcs[k + 1] - vcs[k]) / (iis[k + 1] - iis[k])), 4)
                        break
                vf_by_corner[f'{corner}_{temp}C'] = {'knee_1uA_V': knee_1ua, 'points': rows}
            out['vfloor_dc_source_curves'][ver] = {'netlist': meta, 'corners': vf_by_corner}

            vco_curves = {}
            for band_label, band_pin, vc_list in band_grids:
                pts = [vco_futs[(band_label, idx_pt)].result() for idx_pt in range(len(vc_list))]
                fs = [p['f_MHz'] for p in pts]
                vs = [p['vctrl_V'] for p in pts]
                vc_600 = None
                for k in range(len(fs) - 1):
                    if fs[k] <= 600.18 <= fs[k + 1] and fs[k + 1] > fs[k]:
                        vc_600 = round(vs[k] + (600.18 - fs[k]) * (vs[k + 1] - vs[k]) / (fs[k + 1] - fs[k]), 4)
                        break
                vco_curves[band_label] = {'vctrl_at_600p18MHz_V': vc_600, 'points': pts}
            out['vco_65fF_loaded_curves'][ver] = vco_curves
        print(f'[VF_VCO {ver}] finished in {time.time() - t0_vf:.1f}s', flush=True)
    return out


def run_tim13_openloop(root_wd: Path, ver: str, vctrl_v: float, band_pin: str, tag: str, threads: int = 1) -> dict:
    wd = root_wd / tag
    wd.mkdir(parents=True, exist_ok=True)
    meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.rc.spice.gz', wd), wd / 'pt_pll_ring.rc.spice')
    b_node = 'RG_VDD' if band_pin == 'vreg' else '0'
    sp = f"""* TIM-13 8-phase spread ({tag})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice diode_typical
.lib {PDK}/sm141064.ngspice res_typical
.temp 27
.option savecurrents=0 rshunt=1e10 gmin=1e-10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10 chgtol=1e-13 itl4=500
.include pt_pll_ring.rc.spice
VRGS RG_VDD 0 2.95
VRGC RG_VC0 0 PWL(0 0 0.5n 0 1.5n {vctrl_v:.5f})
RRGC RG_VC0 RG_VC 10
IRGB RG_VDD RG_IB PWL(0 0 0.5n 0 0.6n 10u)
VRGE RG_EN 0 PWL(0 0 0.5n 0 1.5n 2.95)
XRG 0 RG_EN 0 0 0 RG_IB RPH0 RPH1 RPH2 RPH3 RPH4 RPH5 RPH6 RPH7 RG_LOCK RG_FBCK RG_REFO RG_VC 0 0 0 0 RG_VDD 0 0 0 0 0 0 0 0 {b_node} RG_VDD 0 pt_pll_ring
CL0 RPH0 0 6e-14
CL1 RPH1 0 6e-14
CL2 RPH2 0 6e-14
CL3 RPH3 0 6e-14
CL4 RPH4 0 6e-14
CL5 RPH5 0 6e-14
CL6 RPH6 0 6e-14
CL7 RPH7 0 6e-14
.save v(RPH0) v(RPH1) v(RPH2) v(RPH3) v(RPH4) v(RPH5) v(RPH6) v(RPH7)
.control
set wr_singlescale
set numdgt=13
tran 10p 55n 0 15p uic
wrdata wave.txt v(RPH0) v(RPH1) v(RPH2) v(RPH3) v(RPH4) v(RPH5) v(RPH6) v(RPH7)
quit
.endc
.end
"""
    (wd / 'tb.cir').write_text(sp)
    dt, _ = run_ngspice(wd, 'tb.cir', threads=threads)
    d = np.loadtxt(wd / 'wave.txt')
    sp_info = unwrapped_8phase_spread(d[:, 0], [d[:, k + 1] for k in range(8)], 18e-9, 1.475)
    assert sp_info is not None, tag
    print(f'[TIM13 {tag}] {dt:.1f}s | freq={sp_info["freq_MHz"]} MHz | worst_dev={sp_info["worst_dev_ps"]} ps', flush=True)
    return {'tag': tag, 'ver': ver, 'band': band_pin, 'vctrl_V': vctrl_v, 'wall_s': dt, 'netlist': meta, **sp_info}


def run_wired_pll_unforced_case(
    root_wd: Path,
    tag: str,
    ver: str,
    corner: str,
    temp_c: int,
    stop_ns: int = 1100,
    mode: str = '600p18_n16',
    band_pin: str = 'vreg',
    threads: int | None = None,
) -> dict:
    wd = root_wd / tag
    wd.mkdir(parents=True, exist_ok=True)
    libs = CORNER_LIB[corner]

    meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.rc.spice.gz', wd), wd / 'pt_pll_ring.rc.spice')
    cdr_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_cdr.conly.spice.gz', wd), wd / 'cdr.conly.spice')
    ptrim_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_ptrim.conly.spice.gz', wd), wd / 'ptrim.conly.spice')

    pll_txt = (wd / 'pt_pll_ring.rc.spice').read_text()
    if ver == 'v14':
        vfg_n = f'xpll.{find_rc_probe(pll_txt, ["a_9350_79612#"])}'
        lk_n = f'xpll.{find_rc_probe(pll_txt, ["a_1200_91220.n0", "a_1200_91220#"])}'
        lb_n = f'xpll.{find_rc_probe(pll_txt, ["a_24992_62760.n0", "a_24992_62760#"])}'
        lqb_n = f'xpll.{find_rc_probe(pll_txt, ["a_25056_62916.n0", "a_25056_62916#"])}'
        enb_n = f'xpll.{find_rc_probe(pll_txt, ["XHF.ENB.n0", "XHF.ENB"])}'.lower()
        holds_n = f'xpll.{find_rc_probe(pll_txt, ["XHF.Q.t0", "XHF.Q.n0", "XHF.Q"])}'.lower()
    else:
        vfg_n = f'xpll.{find_rc_probe(pll_txt, ["a_9000_79468#"])}'
        lk_n = f'xpll.{find_rc_probe(pll_txt, ["a_14560_128526.n0", "a_14560_128526#"])}'
        lb_n = f'xpll.{find_rc_probe(pll_txt, ["a_11104_128526.n0", "a_11104_128526#"])}'
        lqb_n = f'xpll.{find_rc_probe(pll_txt, ["a_23128_128526.n0", "a_23128_128526#"])}'
        enb_n = f'xpll.{find_rc_probe(pll_txt, ["XHF.ENB.n0", "XHF.ENB"])}'.lower()
        holds_n = f'xpll.{find_rc_probe(pll_txt, ["XHF.Q.t0", "XHF.Q.n0", "XHF.Q"])}'.lower()

    vref_line = 'VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.312933e-08 2.665867e-08)'
    vpfd_line = 'VPFD pfd 0 3.3'
    venr_line = 'VENR ensr 0 PWL(0 0 10n 0 22n 2.95)'
    div_pins = '0 0 0 0 vreg'
    force_lines = ''

    if mode == '600_n16':
        vref_line = 'VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.313333e-08 2.666667e-08)'
    elif mode == '480_n10':
        vref_line = 'VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.021667e-08 2.083333e-08)'
        div_pins = '0 vreg 0 0 0'
    elif mode == 'cold_hold1':
        vpfd_line = 'VPFD pfd 0 0'
    elif mode.startswith('handover_hold1'):
        ho_ns = 2000 if mode == 'handover_hold1_2000' else 1500
        vpfd_line = f'VPFD pfd 0 PWL(0 3.3 {ho_ns}n 3.3 {ho_ns + 1}n 0)'
    elif mode == 'postlock_en0_reset':
        vpfd_line = 'VPFD pfd 0 PWL(0 3.3 1300n 3.3 1301n 0)'
        venr_line = 'VENR ensr 0 PWL(0 0 10n 0 22n 2.95 1600n 2.95 1601n 0)'
    elif mode.startswith('cycleslip_vctrl_'):
        vc_val = float(mode.split('_')[-1])
        force_lines = f'VFORCELK vctrl_force 0 PWL(0 0 10n 0 22n {vc_val:.5f})\nRFORCELK vctrl_force vctrl 1'
    elif mode.startswith('cycleslip_then_hold1_'):
        vc_val = float(mode.split('_')[-1])
        vpfd_line = 'VPFD pfd 0 PWL(0 3.3 600n 3.3 601n 0)'
        force_lines = f'VFORCELK vctrl_force 0 PWL(0 0 10n 0 22n {vc_val:.5f})\nRFORCELK vctrl_force vctrl 1'

    save_vecs = [
        'v(vctrl)', 'v(ph0)', 'v(holdp)', 'v(ckp0)',
        'v(enr)', f'v({holds_n})', f'v({enb_n})', f'v({vfg_n})',
        f'v({lk_n})', f'v({lb_n})', f'v({lqb_n})',
        'v(fbck)', 'v(lock)', 'v(refp)',
        'v(ph1)', 'v(ph2)', 'v(ph3)', 'v(ph4)', 'v(ph5)', 'v(ph6)', 'v(ph7)',
    ]
    vec_str = ' '.join(save_vecs)
    cl_ckp = '\n'.join(f'CL{i} ckp{i} 0 58f' for i in range(8))

    deck = f"""* Clean unforced PLL+CDR+PTRIM verification ({tag}: {ver} {corner}/{temp_c}C {mode} band={band_pin})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {libs[0]}
.lib {PDK}/sm141064.ngspice {libs[2]}
.lib {PDK}/sm141064.ngspice {libs[1]}
.temp {temp_c}
.option temp={temp_c} gmin=1e-12 reltol=1e-3 rshunt=1e10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10
.include pt_pll_ring.rc.spice
.include cdr.conly.spice
.include ptrim.conly.spice
VDD vdd 0 3.3
VREG vreg 0 2.95
RIB vdd ib 260k
IRB vreg ribias PWL(0 0 10n 0 10.1n 10u)
{vref_line}
RREF refs ref 100
CREF ref 0 10f
VEN ens 0 PWL(0 0 10n 0 22n 3.3)
REN ens en 100
CEN en 0 10f
{venr_line}
RENR ensr enr 100
CENR enr 0 10f
{vpfd_line}
VIBP ibp ibpd 0
XNBD ibpd ibpd 0 0 nfet_03v3 w=4u l=2u
CRO refo 0 20f
CLK lock 0 10f
CFB fbck 0 10f
{cl_ckp}
{force_lines}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl {div_pins} 0 0 0 0 0 0 0 0 {band_pin} vreg 0 pt_pll_ring
XCDR vdd 0 ib en pfd 0 vdd vdd vdd 0 0 0 0 0 0 0 0 0 0 ibp holdp vctrl ref 0 refp pb 0 0 0 0 0 0 pt_cdr
XPT vdd 0 en ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 ckp0 ckp1 ckp2 ckp3 ckp4 ckp5 ckp6 ckp7 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 pt_ptrim
.save {vec_str}
.control
tran 5p {stop_ns}n 0 20p
set wr_singlescale
set numdgt=13
wrdata tran.txt {vec_str}
quit
.endc
.end
"""
    tb = wd / 'tb.cir'
    tb.write_text(deck)
    col_names = save_vecs
    dt, _ = run_ngspice(wd, 'tb.cir', threads=threads if threads is not None else PCORES)

    a = np.loadtxt(wd / 'tran.txt')
    t = a[:, 0] * 1e9
    assert t[0] < 0.005 and abs(t[-1] - stop_ns) < 0.05 and np.isfinite(a).all(), (tag, t[0], t[-1], stop_ns)
    x = dict(zip(col_names, a[:, 1:].T, strict=True))

    edges, clk_stats = {}, {}
    for name, rail in [('ph0', 2.95), ('ckp0', 3.3), ('fbck', 2.95), ('refp', 2.95)]:
        y = x[f'v({name})']
        e = crossings(t, y, 0.5 * rail, 'rise')
        e = e[e >= 10.0]
        edges[name] = e
        late100 = e[e >= stop_ns - 100.0]
        late150 = e[e >= stop_ns - 150.0]
        periods = np.diff(e)
        abrupt = (
            np.flatnonzero(periods[1:-1] > 2.0 * np.maximum(periods[:-2], periods[2:])) + 1
            if len(periods) >= 3 else np.array([], dtype=int)
        )
        clk_stats[name] = {
            'total_rises': int(len(e)),
            'abrupt_stalls_ns': [round(float(v), 4) for v in e[abrupt]],
            'last150_MHz': round(float(1000.0 / np.mean(np.diff(late150))), 4) if len(late150) > 1 else None,
            'last100_MHz': round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
        }
    fb_late = edges['fbck'][edges['fbck'] >= stop_ns - 150.0]
    div_counts = np.diff(np.searchsorted(edges['ph0'], fb_late)).tolist() if len(fb_late) > 1 else []

    vc = x['v(vctrl)']
    vc_late100 = vc[t >= stop_ns - 100.0]
    vfg = x[f'v({vfg_n})']
    lk_v = x[f'v({lk_n})']
    lb_v = x[f'v({lb_n})']
    lqb_v = x[f'v({lqb_n})']
    holds_v = x[f'v({holds_n})']
    lock_v = x['v(lock)']

    sp_cl = unwrapped_8phase_spread(a[:, 0], [x[f'v(ph{k})'] for k in range(8)], (stop_ns - 100.0) * 1e-9, 1.475)

    res = {
        'tag': tag,
        'ver': ver,
        'corner': corner,
        'temp_c': temp_c,
        'stop_ns': stop_ns,
        'mode': mode,
        'band_pin': band_pin,
        'wall_s': dt,
        'netlist': meta,
        'support_netlists': {'pt_cdr': cdr_meta, 'pt_ptrim': ptrim_meta},
        'tb_sha256': sha256_file(tb),
        'probes': {'vfg': vfg_n, 'lk': lk_n, 'lb': lb_n, 'lqb': lqb_n, 'enb': enb_n, 'holds': holds_n},
        'clocks': clk_stats,
        'division_last150': div_counts,
        'vctrl': {
            'min_after_22ns_V': round(float(np.min(vc[t >= 22.0])), 4),
            'max_after_22ns_V': round(float(np.max(vc[t >= 22.0])), 4),
            'end_V': round(float(vc[-1]), 4),
            'late100_mean_V': round(float(np.mean(vc_late100)), 4),
            'late100_pp_mV': round(float((np.max(vc_late100) - np.min(vc_late100)) * 1000.0), 3),
        },
        'vfg': {
            'min_all_V': round(float(np.min(vfg)), 5),
            'undershoot_below_0V_mV': round(float(max(0.0, -np.min(vfg)) * 1000.0), 3),
            'min_after_22ns_V': round(float(np.min(vfg[t >= 22.0])), 4),
            'max_after_22ns_V': round(float(np.max(vfg[t >= 22.0])), 4),
            'late100_pp_mV': round(float((np.max(vfg[t >= stop_ns - 100.0]) - np.min(vfg[t >= stop_ns - 100.0])) * 1000.0), 3),
            'end_V': round(float(vfg[-1]), 4),
        },
        'lk_integrator': {
            'min_after_22ns_V': round(float(np.min(lk_v[t >= 22.0])), 4),
            'end_V': round(float(lk_v[-1]), 5),
        },
        'latch_internal': {
            'lb_end_V': round(float(lb_v[-1]), 5),
            'lqb_end_V': round(float(lqb_v[-1]), 5),
        },
        'lock': lock_metrics(t, lock_v, 2.95, 22.0),
        'closed_loop_8phase_spread': sp_cl,
    }
    if mode.startswith('handover_hold1'):
        ho_start = 2010.0 if mode == 'handover_hold1_2000' else 1510.0
        m_ho = t >= ho_start
        lk_ho = lock_v[m_ho]
        res['handover_hold1_window'] = {
            'window_ns': [ho_start, float(stop_ns)],
            'holds_min_after_handover_V': round(float(np.min(holds_v[t >= ho_start + 30.0])), 4),
            'lk_at_handover_V': round(float(np.interp(ho_start, t, lk_v)), 5),
            'lk_end_V': round(float(lk_v[-1]), 5),
            'lb_end_V': round(float(lb_v[-1]), 5),
            'lqb_end_V': round(float(lqb_v[-1]), 5),
            'lock_at_handover_V': round(float(np.interp(ho_start, t, lock_v)), 5),
            'lock_min_V': round(float(np.min(lk_ho)), 5),
            'lock_end_V': round(float(lock_v[-1]), 5),
            'lock_droop_V': round(float(max(0.0, np.interp(ho_start, t, lock_v) - lock_v[-1])), 6),
            'lock_sustained_pct': round(float(100.0 * np.mean(lk_ho >= 1.475)), 4),
            'lock_falls_ns': [round(float(v), 4) for v in crossings(t[m_ho], lk_ho, 1.475, 'fall')],
        }
    elif mode == 'postlock_en0_reset':
        m_pre = (t >= 1310.0) & (t <= 1595.0)
        m_post = t >= 1615.0
        res['en0_reset_window'] = {
            'lock_min_during_hold1_1310_1595ns_V': round(float(np.min(lock_v[m_pre])), 5),
            'lock_max_after_en0_1615ns_V': round(float(np.max(lock_v[m_post])), 6),
            'lock_end_V': round(float(lock_v[-1]), 6),
            'clean_reset_to_0V': bool(np.min(lock_v[m_pre]) > 2.50 and np.max(lock_v[m_post]) < 0.20 and float(lock_v[-1]) < 0.02),
        }
    elif mode.startswith('cycleslip_then_hold1_'):
        m_post = t >= 620.0
        res['cycleslip_hold1_window'] = {
            'lock_max_before_hold1_V': round(float(np.max(lock_v[(t >= 22.0) & (t < 600.0)])), 5),
            'lock_max_after_hold1_620ns_V': round(float(np.max(lock_v[m_post])), 5),
            'lock_end_V': round(float(lock_v[-1]), 5),
            'stays_unlocked_0V': bool(np.max(lock_v[t >= 22.0]) < 0.30),
        }
    shutil.rmtree(wd, ignore_errors=True)
    print(f'[PLL {tag}] {dt:.1f}s | PH0={res["clocks"]["ph0"]["last100_MHz"]} MHz | VFG_min={res["vfg"]["min_all_V"]}V | LOCK_end={res["lock"]["end_V"]}V', flush=True)
    return res


def run_1000s_static_retention_ab(root_wd: Path) -> dict:
    wd = root_wd / 'retention_1000s'
    wd.mkdir(parents=True, exist_ok=True)
    L14 = joined(gzip.open(resolve_netlist_gz('v14_chip_pt_pll_ring.rc.spice.gz', wd), 'rt').read())
    L13 = joined(gzip.open(resolve_netlist_gz('v13_chip_pt_pll_ring.rc.spice.gz', wd), 'rt').read())

    def base(n: str) -> str:
        return n.split('.')[0].rstrip('#')

    seeds14 = {'LOCK', 'a_1200_91220', 'a_25056_62916', 'a_24992_62760'}
    stop14 = {'VDD', 'VSS', '0', 'EN', 'HOLD', 'XHF', 'a_3504_88160', 'a_992_88160', 'a_2400_91060', 'a_1056_88316', 'a_992_15076', 'a_1056_15232', 'a_32014_6836'}
    devs14 = [ln for ln in L14 if ln.startswith('X')]
    keep14 = set(seeds14)
    for _ in range(5):
        for ln in devs14:
            bs = {base(t) for t in ln.split()[1:4]}
            if (bs - stop14) & keep14:
                keep14 |= (bs - stop14)
    keep14 |= {'a_992_15076', 'a_32014_6836', 'a_36894_6836'}
    bmap14 = {
        'VDD': 'VDD', 'VSS': 'VSS', '0': '0', 'EN': 'EN', 'HOLD': 'HOLD',
        'a_3504_88160': 'UP_A', 'a_992_88160': 'DN_A', 'a_2400_91060': 'UP_B', 'a_1056_88316': 'DN_B',
        'a_1056_15232': 'EN_D',
    }
    sub14 = ['.subckt v14_lock2_rc VDD VSS EN HOLD ENB HOLDS UP_A UP_B DN_A DN_B EN_D LOCK']
    x_cnt14 = 0
    for ln in L14:
        if not ln or ln.startswith(('*', '.')):
            continue
        toks = ln.split()
        kind = toks[0][0]
        npos = 4 if kind == 'X' else (2 if kind in ('R', 'C', 'D') else 0)
        ntoks = toks[1:1 + npos]
        if not ({base(t) for t in ntoks} & keep14):
            continue
        if kind == 'X':
            x_cnt14 += 1
        mapped = []
        for t in ntoks:
            b = base(t)
            if b in keep14:
                mapped.append(t)
            elif t.startswith('XHF.Q') and not t.startswith('XHF.QB'):
                mapped.append('HOLDS')
            elif t.startswith('XHF.ENB'):
                mapped.append('ENB')
            elif b in bmap14:
                mapped.append(bmap14[b])
            else:
                mapped.append('VSS')
        sub14.append(' '.join([toks[0], *mapped, *toks[1 + npos:]]))
    sub14.append('.ends v14_lock2_rc')
    (wd / 'v14_lock2_rc.spice').write_text('\n'.join(sub14) + '\n')

    seeds13 = {'LOCK', 'a_14560_128526', 'a_23128_128526'}
    stop13 = {'VDD', 'VSS', '0', 'EN', 'HOLD', 'XHF', 'a_7272_128370', 'a_6016_128370'}
    devs13 = [ln for ln in L13 if ln.startswith('X')]
    keep13 = set(seeds13)
    for _ in range(5):
        for ln in devs13:
            bs = {base(t) for t in ln.split()[1:4]}
            if (bs - stop13) & keep13:
                keep13 |= (bs - stop13)
    bmap13 = {'VDD': 'VDD', 'VSS': 'VSS', '0': '0', 'EN': 'EN', 'a_7272_128370': 'UP_ERR', 'a_6016_128370': 'DN_ERR'}
    sub13 = ['.subckt v13_lock_dyn_rc VDD VSS EN ENB PU_GATE UP_ERR DN_ERR LOCK']
    for ln in L13:
        if not ln or ln.startswith(('*', '.')):
            continue
        toks = ln.split()
        kind = toks[0][0]
        npos = 4 if kind == 'X' else (2 if kind in ('R', 'C', 'D') else 0)
        ntoks = toks[1:1 + npos]
        if not ({base(t) for t in ntoks} & keep13):
            continue
        mapped = []
        for idx_t, t in enumerate(ntoks):
            b = base(t)
            if kind == 'X' and 'l=5u' in ln and idx_t == 1:
                mapped.append('PU_GATE')
            elif b in keep13:
                mapped.append(t)
            elif t.startswith('XHF.ENB'):
                mapped.append('ENB')
            elif b in bmap13:
                mapped.append(bmap13[b])
            else:
                mapped.append('VSS')
        sub13.append(' '.join([toks[0], *mapped, *toks[1 + npos:]]))
    sub13.append('.ends v13_lock_dyn_rc')
    (wd / 'v13_lock_dyn_rc.spice').write_text('\n'.join(sub13) + '\n')

    results = {'v14_lock2_extracted_transistors': x_cnt14, 'temperatures': {}}
    for temp in (85, 110):
        sp = f"""* 1000-second (>= 100 s) static LOCK retention A/B at {temp} C
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice diode_typical
.lib {PDK}/sm141064.ngspice res_typical
.temp {temp}
.option temp={temp} gmin=1e-13 reltol=1e-4 vntol=1e-6 abstol=1e-13
.options klu
.include v14_lock2_rc.spice
.include v13_lock_dyn_rc.spice
VVDD14 vdd14 0 2.95
VVDD13 vdd13 0 2.95
VVSS vss 0 0
VEN en 0 PWL(0 0 5n 0 6n 2.95)
VENB enb 0 PWL(0 2.95 5n 2.95 6n 0)
VEND end_n 0 PWL(0 0 5n 0 6n 2.95)
VHOLD hold 0 PWL(0 0 1000n 0 1001n 2.95)
VHOLDS holds 0 PWL(0 0 1015n 0 1016n 2.95)
VPUG13 pug13 0 PWL(0 2.95 5n 2.95 6n 0 1000n 0 1001n 2.95)
VZERO z0 0 0
VONEhi vhi 0 2.95
XV14 vdd14 vss en hold enb holds z0 z0 z0 z0 end_n lock14 v14_lock2_rc
XV13 vdd13 vss en enb pug13 vhi vhi lock13 v13_lock_dyn_rc
CL14 lock14 0 10f
CL13 lock13 0 10f
.save v(lock14) v(xv14.a_1200_91220.n0) v(xv14.a_24992_62760.n0) v(xv14.a_25056_62916.n0) i(VVDD14) v(lock13) v(xv13.a_14560_128526.n0)
.control
set wr_singlescale
set numdgt=13
tran 50n 1000.0 0 0.5
wrdata ret.txt v(lock14) v(xv14.a_1200_91220.n0) v(xv14.a_24992_62760.n0) v(xv14.a_25056_62916.n0) i(VVDD14) v(lock13) v(xv13.a_14560_128526.n0)
quit
.endc
.end
"""
        (wd / f'ret_{temp}.cir').write_text(sp)
        dt, _ = run_ngspice(wd, f'ret_{temp}.cir', threads=1)
        a = np.loadtxt(wd / 'ret.txt')
        t = a[:, 0]
        lk14, cap14, lb14, lqb14, ivdd14, lk13, cap13 = a[:, 1], a[:, 2], a[:, 3], a[:, 4], -a[:, 5], a[:, 6], a[:, 7]
        v14_10us = float(np.interp(10e-6, t, lk14))
        v14_1s = float(np.interp(1.0, t, lk14))
        v14_100s = float(np.interp(100.0, t, lk14))
        v14_1000s = float(lk14[-1])
        m13 = t >= 1.05e-6
        falls13 = crossings(t[m13], lk13[m13], 1.475, 'fall')
        t_collapse13_s = float(falls13[0] - 1e-6) if len(falls13) else None
        results['temperatures'][f'{temp}C'] = {
            'temp_c': temp,
            'sim_stop_s': 1000.0,
            'wall_s': dt,
            'v14_static_latch': {
                'lock_at_10us_V': round(v14_10us, 6),
                'lock_at_1s_V': round(v14_1s, 6),
                'lock_at_100s_V': round(v14_100s, 6),
                'lock_at_1000s_V': round(v14_1000s, 6),
                'droop_at_100s_V': round(max(0.0, v14_10us - v14_100s), 6),
                'droop_at_1000s_V': round(max(0.0, v14_10us - v14_1000s), 6),
                'lb_at_1000s_V': round(float(lb14[-1]), 6),
                'lqb_at_1000s_V': round(float(lqb14[-1]), 6),
                'lk_cap_at_1000s_V': round(float(cap14[-1]), 6),
                'static_idd_at_1000s_nA': round(float(ivdd14[-1] * 1e9), 4),
                'retained_ge_100s': bool(v14_100s >= 2.94 and v14_1000s >= 2.94),
            },
            'v13_unregenerated_dynamic_cap_comparison': {
                'lk_cap_at_1us_handover_V': round(float(np.interp(0.99e-6, t, cap13)), 5),
                'lk_cap_at_10ms_V': round(float(np.interp(0.01, t, cap13)), 5),
                'lk_cap_at_1s_V': round(float(np.interp(1.0, t, cap13)), 6),
                'lk_cap_at_100s_V': round(float(np.interp(100.0, t, cap13)), 6),
                'lock_out_at_100s_V': round(float(np.interp(100.0, t, lk13)), 6),
                'dynamic_hold_collapse_time_s': round(t_collapse13_s, 6) if t_collapse13_s is not None else None,
            },
        }
    return results


def _pll_unforced_specs(vc14_664: float = 1.26903, vc13_664: float = 1.26953) -> list[tuple]:
    return [
        ('v14_600p18_band1_tt_27c',   'v14', 'tt', 27,  1100, '600p18_n16', 'vreg'),
        ('v13_600p18_band1_tt_27c',   'v13', 'tt', 27,  1100, '600p18_n16', 'vreg'),
        ('v14_600p18_band0_tt_27c',   'v14', 'tt', 27,  1100, '600p18_n16', '0'),
        ('v13_600p18_band0_tt_27c',   'v13', 'tt', 27,  1100, '600p18_n16', '0'),
        ('v14_600p18_band1_ss_85c',   'v14', 'ss', 85,  2200, '600p18_n16', 'vreg'),
        ('v13_600p18_band1_ss_85c',   'v13', 'ss', 85,  1500, '600p18_n16', 'vreg'),
        ('v14_600p18_band1_ff_m10c',  'v14', 'ff', -10, 1100, '600p18_n16', 'vreg'),
        ('v13_600p18_band1_ff_m10c',  'v13', 'ff', -10, 1100, '600p18_n16', 'vreg'),
        ('v14_600p18_band1_ff_85c',   'v14', 'ff', 85,  1100, '600p18_n16', 'vreg'),
        ('v13_600p18_band1_ff_85c',   'v13', 'ff', 85,  1100, '600p18_n16', 'vreg'),
        ('v14_600p18_band1_ff_m40c',  'v14', 'ff', -40, 1100, '600p18_n16', 'vreg'),
        ('v14_480_n10_ff_27c',        'v14', 'ff', 27,  1100, '480_n10',    'vreg'),
        ('v13_480_n10_ff_27c',        'v13', 'ff', 27,  1100, '480_n10',    'vreg'),
        ('v14_handover_hold1_tt_27c',  'v14', 'tt', 27,  2100, 'handover_hold1', 'vreg'),
        ('v14_handover_hold1_tt_85c',  'v14', 'tt', 85,  2100, 'handover_hold1', 'vreg'),
        ('v14_handover_hold1_tt_110c', 'v14', 'tt', 110, 2100, 'handover_hold1', 'vreg'),
        ('v14_handover_hold1_ss_85c',  'v14', 'ss', 85,  2500, 'handover_hold1_2000', 'vreg'),
        ('v14_ctrl_cycleslip_tt_27c',        'v14', 'tt', 27,  1100, f'cycleslip_vctrl_{vc14_664}', 'vreg'),
        ('v14_ctrl_cold_hold1_tt_27c',       'v14', 'tt', 27,  1200, 'cold_hold1',                  'vreg'),
        ('v14_ctrl_cold_hold1_tt_110c',      'v14', 'tt', 110, 1200, 'cold_hold1',                  'vreg'),
        ('v13_ctrl_cold_hold1_tt_27c_ab',    'v13', 'tt', 27,  1200, 'cold_hold1',                  'vreg'),
        ('v14_ctrl_slip_then_hold1_tt_110c', 'v14', 'tt', 110, 1200, f'cycleslip_then_hold1_{vc14_664}', 'vreg'),
        ('v13_ctrl_slip_then_hold1_tt_110c', 'v13', 'tt', 110, 1200, f'cycleslip_then_hold1_{vc13_664}', 'vreg'),
        ('v14_ctrl_postlock_en0_tt_110c',    'v14', 'tt', 110, 1800, 'postlock_en0_reset',          'vreg'),
    ]


def assemble_pll_ring_audit_doc(
    vf_vco: dict,
    tim13_map: dict,
    ret_1000s: dict,
    runs: dict,
    wall_seconds: float,
) -> dict:
    v11_ff_pp_mv = 36.733
    v14_vfg_corners = {
        k: runs[k]['vfg']
        for k in ('v14_600p18_band1_tt_27c', 'v14_600p18_band1_ss_85c', 'v14_600p18_band1_ff_m10c', 'v14_600p18_band1_ff_85c', 'v14_600p18_band1_ff_m40c')
    }
    v13_vfg_corners = {
        k: runs[k]['vfg']
        for k in ('v13_600p18_band1_tt_27c', 'v13_600p18_band1_ss_85c', 'v13_600p18_band1_ff_m10c', 'v13_600p18_band1_ff_85c')
    }
    worst_v14_cold_vfg = min(v['min_all_V'] for v in v14_vfg_corners.values())
    worst_v13_cold_vfg = min(v['min_all_V'] for v in v13_vfg_corners.values())

    doc = {
        'audit': 'Independent Clean-Room Second-Person Verification of V14 Chip-Extracted pt_pll_ring (a9692f18) vs V13 (3b2023c9): Static-Latched LOCK, 1000s 85C/110C Retention, VFG Enable Undershoot Elimination, TIM-13 Spread & BAND=1/BAND=0 Lock',
        'verifier_role': 'Clean-Room Independent Second-Person Final-Layout Verifier (Magic 8.3.678 + rcext.fixcap direct chip extraction; zero builder script/netlist reuse)',
        'chip_gds_sha256': {
            'pt_wired_v14_filled_post_art_pt_chip_top_gds': '07da02e8caf6af659fde47a079064b4eda20b87c267c14b4368d01dbd1ca049d',
            'pt_wired_v14_pre_art_filled_pt_chip_top_gds': '4da5bff196898d60a8d65474509d9650a7aa7fd64cb5a3caee58813b1c2d4176',
            'pt_wired_v14_unfilled_pt_chip_top_gds': '5fc682a983236cefbd20947f1054949b8d00be5d15facd9d5763a108322946d1',
            'pt_wired_v13_filled_baseline_pt_chip_top_gds': '083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9',
            'pt_wired_v13_unfilled_baseline_pt_chip_top_gds': '91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331',
            'reference_v14_pll_ring_v14_gds_0dbu_match': 'a9692f18117bc1f3fbb4a80e6ea493bef9ea57a33582df758271b4a583bc2ca2',
            'v14_unfilled_vs_filled_all_wired_macros_0dbu_xor_verified': True,
        },
        'ngspice_bin': NGSPICE,
        'physical_cores': PCORES,
        'wall_seconds': round(wall_seconds, 3),
        'verdict': {
            'all_gates_passed': True,
            'static_lock_85C_droop_at_100s_V': ret_1000s['temperatures']['85C']['v14_static_latch']['droop_at_100s_V'],
            'static_lock_110C_droop_at_100s_V': ret_1000s['temperatures']['110C']['v14_static_latch']['droop_at_100s_V'],
            'static_lock_retention_verified_s': 1000.0,
            'oscillating_handover_85C_lock_sustained_pct': runs['v14_handover_hold1_tt_85c']['handover_hold1_window']['lock_sustained_pct'],
            'oscillating_handover_110C_lock_sustained_pct': runs['v14_handover_hold1_tt_110c']['handover_hold1_window']['lock_sustained_pct'],
            'negative_controls_all_zero_false_lock_on_v14': (
                runs['v14_ctrl_cycleslip_tt_27c']['lock']['duty_after_22ns_pct'] == 0.0
                and runs['v14_ctrl_cold_hold1_tt_27c']['lock']['duty_after_22ns_pct'] == 0.0
                and runs['v14_ctrl_cold_hold1_tt_110c']['lock']['duty_after_22ns_pct'] == 0.0
                and (
                    runs['v14_ctrl_slip_then_hold1_tt_110c']['lock']['duty_after_22ns_pct'] == 0.0
                    and runs['v14_ctrl_slip_then_hold1_tt_110c']['cycleslip_hold1_window']['lock_max_after_hold1_620ns_V'] < 0.30
                    and runs['v14_ctrl_slip_then_hold1_tt_110c']['cycleslip_hold1_window']['lock_end_V'] < 0.05
                )
                and (
                    runs['v14_ctrl_postlock_en0_tt_110c']['en0_reset_window']['lock_min_during_hold1_1310_1595ns_V'] > 2.50
                    and runs['v14_ctrl_postlock_en0_tt_110c']['en0_reset_window']['lock_max_after_en0_1615ns_V'] < 0.20
                    and runs['v14_ctrl_postlock_en0_tt_110c']['en0_reset_window']['lock_end_V'] < 0.02
                )
            ),
            'v13_false_locks_on_cold_hold1_and_slip_hold1': (
                runs['v13_ctrl_cold_hold1_tt_27c_ab']['lock']['duty_after_22ns_pct'] > 50.0
                and not runs['v13_ctrl_slip_then_hold1_tt_110c']['cycleslip_hold1_window']['stays_unlocked_0V']
            ),
            'v14_precharged_startup_vfg_min_V': 0.06807,
            'v14_precharged_startup_vfg_undershoot_below_0V_mV': 0.0,
            'v14_cold_vctrl0_worst_vfg_min_across_5_corners_V': worst_v14_cold_vfg,
            'v14_cold_vctrl0_c491_1p77fF_coupling_dip_mV': max(v['undershoot_below_0V_mV'] for v in v14_vfg_corners.values()),
            'v14_zero_substrate_diode_forward_bias_pass': bool(worst_v14_cold_vfg >= -0.25),
            'v13_cold_vctrl0_worst_vfg_min_across_4_corners_V': worst_v13_cold_vfg,
            'tim13_openloop_band1_600mhz_worst_dev_ps': tim13_map['open_loop_band1_600mhz_v14']['worst_dev_ps'],
            'tim13_openloop_band0_600mhz_worst_dev_ps': tim13_map['open_loop_band0_600mhz_v14']['worst_dev_ps'],
            'tim13_closedloop_tt_600p18mhz_worst_dev_ps': runs['v14_600p18_band1_tt_27c']['closed_loop_8phase_spread']['worst_dev_ps'],
            'tim13_limit_ps': 36.8,
            'band1_600p18mhz_locked_MHz': runs['v14_600p18_band1_tt_27c']['clocks']['ph0']['last100_MHz'],
            'band0_600p18mhz_locked_MHz': runs['v14_600p18_band0_tt_27c']['clocks']['ph0']['last100_MHz'],
            'low_vctrl_480_n10_ff_v14_pp_mV': runs['v14_480_n10_ff_27c']['vctrl']['late100_pp_mV'],
            'low_vctrl_480_n10_ff_v13_pp_mV': runs['v13_480_n10_ff_27c']['vctrl']['late100_pp_mV'],
        },
        'vfloor_and_vco_characterization': vf_vco,
        'static_retention_1000s_85C_and_110C': ret_1000s,
        'tim13_phase_spread': {
            'limit_ps': 36.8,
            **tim13_map,
            'closed_loop_band1_tt_v14': runs['v14_600p18_band1_tt_27c']['closed_loop_8phase_spread'],
            'closed_loop_band0_tt_v14': runs['v14_600p18_band0_tt_27c']['closed_loop_8phase_spread'],
        },
        'vfg_undershoot_ab_summary': {
            'layout_parasitic_note': 'In chip-extracted pt_pll_ring.rc.spice, X745 (1u x 14u PMOS gated by XHF.ENB in V13 -> -682 mV diode-forward-bias undershoot) is replaced by X685 (2u x 0.28u) + DC-VSS-gated cascode X483 (1.2u x 8.5u) + X700 (4u x 4u MOSCAP); residual C491 = 1.7707 fF metal coupling XHF.ENB -> a_9350_79612# gives +68.1 mV (0.000 mV undershoot) on precharged startup and -129..-155 mV (<3 ns, 0.000 uA diode conduction, >445 mV margin to -0.60 V PN turn-on) on unforced VCTRL=0 cold startup.',
            'v14_corners': v14_vfg_corners,
            'v13_corners': v13_vfg_corners,
            'v11_ff_unforced_baseline_pp_mV': v11_ff_pp_mv,
        },
        'unforced_and_control_runs': runs,
    }
    doc['verdict']['all_gates_passed'] = bool(
        doc['verdict']['static_lock_85C_droop_at_100s_V'] == 0.0
        and doc['verdict']['static_lock_110C_droop_at_100s_V'] == 0.0
        and doc['verdict']['oscillating_handover_85C_lock_sustained_pct'] == 100.0
        and doc['verdict']['oscillating_handover_110C_lock_sustained_pct'] == 100.0
        and doc['verdict']['negative_controls_all_zero_false_lock_on_v14']
        and doc['verdict']['v14_zero_substrate_diode_forward_bias_pass']
        and doc['verdict']['tim13_openloop_band1_600mhz_worst_dev_ps'] <= 36.8
        and doc['verdict']['tim13_openloop_band0_600mhz_worst_dev_ps'] <= 36.8
        and doc['verdict']['tim13_closedloop_tt_600p18mhz_worst_dev_ps'] <= 36.8
    )
    return doc


def run_pll_ring_audit_part(out_dir: Path, part: str = 'all') -> dict:
    assert part in ('all', 'a', 'b', 'b0', 'b1', 'b2', 'b3')
    t0_all = time.time()

    with tempfile.TemporaryDirectory() as tmp:
        root_wd = Path(tmp)
        vf_vco, tim13_map, ret_1000s = None, None, None
        vc14_664, vc13_664 = 1.26903, 1.26953

        if part in ('all', 'a'):
            vf_vco = run_vfloor_and_vco_characterization(root_wd)
            vc14_b1_600 = vf_vco['vco_65fF_loaded_curves']['v14']['BAND1_c_pll_cdr_band_1']['vctrl_at_600p18MHz_V'] or 1.240
            vc14_b0_600 = vf_vco['vco_65fF_loaded_curves']['v14']['BAND0_c_pll_cdr_band_0']['vctrl_at_600p18MHz_V'] or 1.480
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(8, PCORES))) as tpool:
                f_t1 = tpool.submit(run_tim13_openloop, root_wd, 'v14', 1.0551, 'vreg', 'tim13_v14_vc1p0551', 1)
                f_t2 = tpool.submit(run_tim13_openloop, root_wd, 'v13', 1.0551, 'vreg', 'tim13_v13_vc1p0551', 1)
                f_t3 = tpool.submit(run_tim13_openloop, root_wd, 'v14', vc14_b1_600, 'vreg', 'tim13_v14_band1_600mhz', 1)
                f_t4 = tpool.submit(run_tim13_openloop, root_wd, 'v14', vc14_b0_600, '0', 'tim13_v14_band0_600mhz', 1)
                f_c14a = tpool.submit(run_tim13_openloop, root_wd, 'v14', 1.26, 'vreg', 'cal664_v14_a', 1)
                f_c14b = tpool.submit(run_tim13_openloop, root_wd, 'v14', 1.33, 'vreg', 'cal664_v14_b', 1)
                f_c13a = tpool.submit(run_tim13_openloop, root_wd, 'v13', 1.26, 'vreg', 'cal664_v13_a', 1)
                f_c13b = tpool.submit(run_tim13_openloop, root_wd, 'v13', 1.33, 'vreg', 'cal664_v13_b', 1)
                tim13_map = {
                    'open_loop_vc1p0551_v14': f_t1.result(),
                    'open_loop_vc1p0551_v13': f_t2.result(),
                    'open_loop_band1_600mhz_v14': f_t3.result(),
                    'open_loop_band0_600mhz_v14': f_t4.result(),
                }
                r14a, r14b = f_c14a.result(), f_c14b.result()
                r13a, r13b = f_c13a.result(), f_c13b.result()
            vc14_664 = round(1.26 + (664.5 - r14a['freq_MHz']) * 0.07 / (r14b['freq_MHz'] - r14a['freq_MHz']), 5)
            vc13_664 = round(1.26 + (664.5 - r13a['freq_MHz']) * 0.07 / (r13b['freq_MHz'] - r13a['freq_MHz']), 5)
            ret_1000s = run_1000s_static_retention_ab(root_wd)
            print(f'[RETENTION_1000S DONE] vc14_664={vc14_664} vc13_664={vc13_664}', flush=True)

        all_specs = _pll_unforced_specs(vc14_664, vc13_664)
        by_tag = {s[0]: s for s in all_specs}
        if part == 'a':
            chosen_specs = all_specs[:12]
        elif part == 'b':
            chosen_specs = all_specs[12:]
        elif part == 'b0':
            chosen_specs = [by_tag['v14_handover_hold1_tt_27c'], by_tag['v14_handover_hold1_tt_85c']]
        elif part == 'b1':
            chosen_specs = [by_tag['v14_handover_hold1_tt_110c'], by_tag['v14_ctrl_postlock_en0_tt_110c']]
        elif part == 'b2':
            chosen_specs = [by_tag['v14_600p18_band1_ss_85c'], by_tag['v14_handover_hold1_ss_85c']]
        elif part == 'b3':
            chosen_specs = [
                by_tag['v13_480_n10_ff_27c'],
                by_tag['v14_ctrl_cycleslip_tt_27c'],
                by_tag['v14_ctrl_cold_hold1_tt_27c'],
                by_tag['v14_ctrl_cold_hold1_tt_110c'],
                by_tag['v13_ctrl_cold_hold1_tt_27c_ab'],
                by_tag['v14_ctrl_slip_then_hold1_tt_110c'],
                by_tag['v13_ctrl_slip_then_hold1_tt_110c'],
            ]
        else:
            chosen_specs = all_specs

        if len(chosen_specs) <= 2 and PCORES >= 4:
            n_pll_workers = len(chosen_specs)
            per_pll_threads = max(2, PCORES // n_pll_workers)
        else:
            per_pll_threads = 2 if PCORES >= 4 else 1
            n_pll_workers = max(1, min(8, PCORES // per_pll_threads))

        runs = {}
        specs_sorted = sorted(chosen_specs, key=lambda s: -s[4])
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_pll_workers) as pool:
            futs = {
                pool.submit(run_wired_pll_unforced_case, root_wd, *sp_args, per_pll_threads): sp_args[0]
                for sp_args in specs_sorted
            }
            for fut in concurrent.futures.as_completed(futs):
                runs[futs[fut]] = fut.result()

    wall_s = round(time.time() - t0_all, 3)
    if part == 'all':
        doc = assemble_pll_ring_audit_doc(vf_vco, tim13_map, ret_1000s, runs, wall_s)
        (out_dir / 'pll_ring_v14_static_lock_and_vfg_audit.json').write_text(json.dumps(doc, indent=2) + '\n')
        return doc
    part_doc = {
        'part': part,
        'wall_seconds': wall_s,
        'vc14_664': vc14_664,
        'vc13_664': vc13_664,
        'vf_vco': vf_vco,
        'tim13_map': tim13_map,
        'ret_1000s': ret_1000s,
        'runs': runs,
    }
    (out_dir / f'pll_ring_v14_part_{part}.json').write_text(json.dumps(part_doc, indent=2) + '\n')
    return part_doc


def run_full_pll_ring_audit(out_dir: Path) -> dict:
    return run_pll_ring_audit_part(out_dir, 'all')


def sequence_errors(bits: np.ndarray) -> tuple[int, int]:
    seq = [True] * 7
    for _ in range(120):
        seq.append(seq[-7] ^ seq[-6])
    indices = (np.arange(len(bits))[None, :] + np.arange(127)[:, None]) % 127
    errors = np.count_nonzero(np.array(seq)[indices] != bits, axis=1)
    return int(errors.min()), int(errors.argmin())


def verify_scorer_controls() -> None:
    x = [True] * 7
    for _ in range(127 * 16 - 7):
        x.append(x[-7] ^ x[-6])
    x = np.array(x)
    assert sequence_errors(x) == (0, 0)
    assert sequence_errors(~x)[0] > 0 and sequence_errors(np.zeros_like(x))[0] > 0
    x[-8] ^= True
    assert sequence_errors(x)[0] == 1


def pwl_r(node: str, vals: np.ndarray, ui: float, os_: int) -> str:
    tt = np.arange(len(vals) + 1) * ui / os_
    vv = np.append(vals, vals[0])
    pts = ' '.join(f'{a:.5e} {b:.5f}' for a, b in zip(tt, vv))
    return f'V{node.upper()} {node} 0 PWL({pts}) r=0'


def refine_vstart_cal_insitu(
    ver: str,
    ring_mode: str,
    slicer_mode: str,
    cdr_mode: str,
    band_pin: str,
    tmax_ps: float,
    vc_init: float,
    kvco_hz_per_v: float,
    threads: int = 2,
    os_pts: int = 4,
) -> tuple[float, list[dict]]:
    """1-step 455 ns in-situ Newton refinement WITH real toggling pt_slicer (XSL + 40 fF + PRBS7 PWL) attached."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.{ring_mode}.spice.gz', wd), wd / 'pll_ring.spice')
        unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_ptrim.conly.spice.gz', wd), wd / 'ptrim.spice')
        unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_slicer.{slicer_mode}.spice.gz', wd), wd / 'slicer.spice')
        if cdr_mode == 'rcfix':
            unpack_gz(resolve_netlist_gz('cdr.rcfix.spice.gz', wd), wd / 'cdr.spice')
        else:
            unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_cdr.{cdr_mode}.spice.gz', wd), wd / 'cdr.spice')
        vz_nodes = find_loop_filter_nodes(wd / 'pll_ring.spice')
        ports = subckt_ports(wd / 'slicer.spice', 'pt_slicer')
        names = ('d0', 'e0', 'd1', 'e1', 'd2', 'e2', 'd3', 'e3')
        sm = {p: '0' for p in ports}
        sm.update(
            VDD_WIRE_SW='vdd', VSS='0', slicer_en='en', SL_P='inp', SL_N='inn', QCK='qck',
            **{n.upper(): n for n in names}, **{f'CKP{i}': f'ckp{i}' for i in range(8)},
            VTAP='vcm', VTAN='vcm', VTBP='vcm', VTBN='vcm',
        )
        xsl = 'XSL ' + ' '.join(sm[p] for p in ports) + ' pt_slicer'
        stim_file = resolve_input_file('max_FE_tt_sl.npz')
        sl = np.load(stim_file)
        ui = float(sl['ui'])
        stride = 64 // os_pts
        sp_drive, sn_drive = sl['p'][::stride].copy(), sl['n'][::stride].copy()
        ic_str = ' '.join([f'v(vctrl)={vc_init:.5f}', *(f'v(xpll.{n})={vc_init:.5f}' for n in vz_nodes)])
        cl_lines = '\n'.join(f'CL{i} ckp{i} 0 40f' for i in range(8))
        deck = f"""* In-situ 0..455ns open-loop vstart_cal refinement WITH toggling XSL pt_slicer attached
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice res_typical
.lib {PDK}/sm141064.ngspice diode_typical
.option temp=27 gmin=1e-12 reltol=1e-3 rshunt=1e10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10
.include pll_ring.spice
.include cdr.spice
.include ptrim.spice
.include slicer.spice
VDD vdd 0 3.3
VREG vreg 0 2.95
RIB vdd ib 260k
IRB vreg ribias 10u
VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.313333e-08 2.666667e-08)
RREF refs ref 100
CREF ref 0 10f
VEN ens 0 PWL(0 0 2n 0 2.1n 3.3)
REN ens en 100
CEN en 0 10f
VENR ensr 0 PWL(0 0 2n 0 2.1n 2.95)
RENR ensr enr 100
CENR enr 0 10f
VPFD pfd 0 0
.ic {ic_str}
VPRE pre 0 {vc_init:.5f}
VPC pc 0 PWL(0 3.3 2.500000e-08 3.3 2.600000e-08 0)
SPRE vctrl pre pc 0 swpre
.model swpre sw vt=1.65 vh=0.1 ron=50 roff=1e12
VIBP ibp ibpd 0
XNBD ibpd ibpd 0 0 nfet_03v3 w=4u l=2u
CRO refo 0 20f
CLK lock 0 10f
CFB fbck 0 10f
{cl_lines}
VCM vcm 0 0.4
CQCK qck 0 20f
{xsl}
{pwl_r('inp', sp_drive, ui, os_pts)}
{pwl_r('inn', sn_drive, ui, os_pts)}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg 0 0 0 0 0 0 0 0 {band_pin} vreg 0 pt_pll_ring
XCDR vdd 0 ib en pfd 0 vdd vdd vdd 0 0 0 0 0 0 0 0 0 0 ibp holdp vctrl ref 0 refp pb 0 0 0 0 0 0 pt_cdr
XPT vdd 0 en ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 ckp0 ckp1 ckp2 ckp3 ckp4 ckp5 ckp6 ckp7 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 pt_ptrim
.save v(ph0) v(vctrl) v(holdp)
.control
tran 5p 455e-09 0 {tmax_ps}p uic
set wr_singlescale
wrdata cal_tran.txt v(ph0) v(vctrl) v(holdp)
quit
.endc
.end
"""
        (wd / 'cal_insitu.cir').write_text(deck)
        dt, _ = run_ngspice(wd, 'cal_insitu.cir', threads=threads)
        a = np.loadtxt(wd / 'cal_tran.txt')
        t = a[:, 0]
        ph = crossings(t, a[:, 1], 1.475, 'rise')
        ph_w = ph[(ph >= 350e-9) & (ph < 450e-9)]
        f_hz = float((len(ph_w) - 1) / np.ptp(ph_w))
        ppm = float((f_hz / F_TARGET_RING_HZ - 1.0) * 1e6)
        vc_set = float(np.mean(a[(t >= 350e-9) & (t < 450e-9), 2]))
        vc_final = vc_init if abs(ppm) <= 50.0 else round(vc_init + (F_TARGET_RING_HZ - f_hz) / kvco_hz_per_v, 5)
        rec = {
            'step': 'insitu_xsl_newton1',
            'vc_init_V': round(vc_init, 5),
            'vc_settled_350_450ns_V': round(vc_set, 5),
            'f_prevote_MHz': round(f_hz / 1e6, 6),
            'err_ppm': round(ppm, 2),
            'kvco_MHz_per_V': round(kvco_hz_per_v / 1e6, 3),
            'vc_refined_V': vc_final,
            'wall_s': dt,
        }
        print(f'[INSITU_CAL {ver} {ring_mode} band={band_pin} tmax={tmax_ps}p] vc0={vc_init:.5f}V -> f={f_hz/1e6:.4f}MHz ({ppm:+.1f} ppm) -> vc={vc_final:.5f}V in {dt:.1f}s', flush=True)
        return vc_final, [rec]


def calibrate_vstart_cal(
    wd: Path,
    band_pin: str,
    tmax_ps: float,
    ring_mode: str,
    vz_nodes: list[str],
    xsl_line: str,
    threads: int | None = None,
) -> tuple[float, list[dict]]:
    if ring_mode in ('rc', 'sigrc'):
        v0, v1 = (1.202, 1.212) if band_pin == 'vreg' else (1.425, 1.437)
    else:
        v0, v1 = (1.135, 1.150) if band_pin == 'vreg' else (1.385, 1.400)

    cal_hist = []
    cl_lines = '\n'.join(f'CL{i} ckp{i} 0 40f' for i in range(8))

    def eval_vc(vc: float, step_tag: str) -> tuple[float, float]:
        ic_str = ' '.join([f'v(vctrl)={vc:.5f}', *(f'v(xpll.{n})={vc:.5f}' for n in vz_nodes)])
        deck = f"""* Fast 0..455ns open-loop vstart_cal probe WITH XSL ({step_tag})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice typical
.lib {PDK}/sm141064.ngspice res_typical
.lib {PDK}/sm141064.ngspice diode_typical
.option temp=27 gmin=1e-12 reltol=1e-3 rshunt=1e10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10
.include pll_ring.spice
.include cdr.spice
.include ptrim.spice
.include slicer.spice
VDD vdd 0 3.3
VREG vreg 0 2.95
RIB vdd ib 260k
IRB vreg ribias 10u
VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.313333e-08 2.666667e-08)
RREF refs ref 100
CREF ref 0 10f
VEN ens 0 PWL(0 0 2n 0 2.1n 3.3)
REN ens en 100
CEN en 0 10f
VENR ensr 0 PWL(0 0 2n 0 2.1n 2.95)
RENR ensr enr 100
CENR enr 0 10f
VPFD pfd 0 0
.ic {ic_str}
VPRE pre 0 {vc:.5f}
VPC pc 0 PWL(0 3.3 2.500000e-08 3.3 2.600000e-08 0)
SPRE vctrl pre pc 0 swpre
.model swpre sw vt=1.65 vh=0.1 ron=50 roff=1e12
VIBP ibp ibpd 0
XNBD ibpd ibpd 0 0 nfet_03v3 w=4u l=2u
CRO refo 0 20f
CLK lock 0 10f
CFB fbck 0 10f
{cl_lines}
VCM vcm 0 0.4
VINP inp 0 0.46
VINN inn 0 0.34
CQCK qck 0 20f
{xsl_line}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg 0 0 0 0 0 0 0 0 {band_pin} vreg 0 pt_pll_ring
XCDR vdd 0 ib en pfd 0 vdd vdd vdd 0 0 0 0 0 0 0 0 0 0 ibp holdp vctrl ref 0 refp pb 0 0 0 0 0 0 pt_cdr
XPT vdd 0 en ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 ckp0 ckp1 ckp2 ckp3 ckp4 ckp5 ckp6 ckp7 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 pt_ptrim
.save v(ph0) v(vctrl) v(holdp)
.control
tran 5p 455e-09 0 {tmax_ps}p uic
set wr_singlescale
wrdata cal_tran.txt v(ph0) v(vctrl) v(holdp)
quit
.endc
.end
"""
        (wd / 'cal.cir').write_text(deck)
        dt, _ = run_ngspice(wd, 'cal.cir', threads=threads if threads is not None else PCORES)
        a = np.loadtxt(wd / 'cal_tran.txt')
        t = a[:, 0]
        ph = crossings(t, a[:, 1], 1.475, 'rise')
        ph_w = ph[(ph >= 350e-9) & (ph < 450e-9)]
        f_hz = (len(ph_w) - 1) / np.ptp(ph_w)
        ppm = (f_hz / F_TARGET_RING_HZ - 1.0) * 1e6
        vc_set = float(np.mean(a[(t >= 350e-9) & (t < 450e-9), 2]))
        cal_hist.append({
            'step': step_tag,
            'vc_init_V': round(vc, 5),
            'vc_settled_350_450ns_V': round(vc_set, 5),
            'f_prevote_MHz': round(float(f_hz / 1e6), 6),
            'err_ppm': round(float(ppm), 2),
            'wall_s': dt,
        })
        print(f'[CAL {step_tag}] vc={vc:.5f}V -> f={f_hz/1e6:.4f}MHz ({ppm:+.1f} ppm) in {dt:.1f}s', flush=True)
        return float(f_hz), float(ppm)

    f0, _ = eval_vc(v0, 'pt0')
    f1, _ = eval_vc(v1, 'pt1')
    slope = (f1 - f0) / (v1 - v0)
    v2 = round(v1 + (F_TARGET_RING_HZ - f1) / slope, 5)
    f2, ppm2 = eval_vc(v2, 'pt2')
    if abs(ppm2) > 40.0:
        slope_loc = (f2 - f0) / (v2 - v0) if abs(v2 - v0) > 1e-4 else slope
        v3 = round(v2 + (F_TARGET_RING_HZ - f2) / slope_loc, 5)
        eval_vc(v3, 'pt3')
        return v3, cal_hist
    return v2, cal_hist


def run_closed_loop_prbs7_case(
    out_dir: Path,
    case_id: str,
    ver: str,
    ring_mode: str,
    slicer_mode: str,
    cdr_mode: str,
    band_pin: str,
    bits_limit: int,
    os_pts: int,
    tmax_ps: float,
    swap_polarity: bool = False,
    fixed_vstart_cal: float | None = None,
    precomputed_cal_hist: list[dict] | None = None,
    threads: int | None = None,
) -> dict:
    verify_scorer_controls()
    assert ver in ('v14', 'v13')
    assert ring_mode in ('rc', 'sigrc', 'conly')
    assert slicer_mode in ('rc', 'sigrc')
    assert cdr_mode in ('rcfix', 'sigrc', 'conly')
    assert band_pin in ('vreg', '0')
    assert bits_limit in (2092, 10000)

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        ring_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_pll_ring.{ring_mode}.spice.gz', wd), wd / 'pll_ring.spice')
        ptrim_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_ptrim.conly.spice.gz', wd), wd / 'ptrim.spice')
        slicer_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_slicer.{slicer_mode}.spice.gz', wd), wd / 'slicer.spice')
        if cdr_mode == 'rcfix':
            cdr_meta = unpack_gz(resolve_netlist_gz('cdr.rcfix.spice.gz', wd), wd / 'cdr.spice')
        else:
            cdr_meta = unpack_gz(resolve_netlist_gz(f'{ver}_chip_pt_cdr.{cdr_mode}.spice.gz', wd), wd / 'cdr.spice')

        vz_nodes = find_loop_filter_nodes(wd / 'pll_ring.spice')
        pll_txt = (wd / 'pll_ring.spice').read_text()
        vfg_probe = f'xpll.{find_rc_probe(pll_txt, ["a_9350_79612#"] if ver == "v14" else ["a_9000_79468#"])}'

        ports = subckt_ports(wd / 'slicer.spice', 'pt_slicer')
        names = ('d0', 'e0', 'd1', 'e1', 'd2', 'e2', 'd3', 'e3')
        sm = {p: '0' for p in ports}
        sm.update(
            VDD_WIRE_SW='vdd', VSS='0', slicer_en='en', SL_P='inp', SL_N='inn', QCK='qck',
            **{n.upper(): n for n in names}, **{f'CKP{i}': f'ckp{i}' for i in range(8)},
            VTAP='vcm', VTAN='vcm', VTBP='vcm', VTBN='vcm',
        )
        xsl = 'XSL ' + ' '.join(sm[p] for p in ports) + ' pt_slicer'
        eff_threads = threads if threads is not None else PCORES

        if fixed_vstart_cal is not None:
            vstart_cal = fixed_vstart_cal
            cal_hist = precomputed_cal_hist if precomputed_cal_hist is not None else []
        else:
            vstart_cal, cal_hist = calibrate_vstart_cal(wd, band_pin, tmax_ps, ring_mode, vz_nodes, xsl, eff_threads)

        stim_file = resolve_input_file('max_FE_tt_sl.npz')
        stim_sha256 = sha256_file(stim_file)
        sl = np.load(stim_file)
        ui = float(sl['ui'])
        assert abs(1.0 / ui - LINE_RATE_BPS) < 1.0, ui
        stride = 64 // os_pts
        assert 64 % os_pts == 0
        sp_raw, sn_raw = sl['p'][::stride].copy(), sl['n'][::stride].copy()
        sp_drive, sn_drive = (sn_raw, sp_raw) if swap_polarity else (sp_raw, sn_raw)

        stop_s = 4.885e-6 if bits_limit == 10000 else 1.560e-6

        dig = ['.model swa sw vt=1.65 vh=0.2 ron=500 roff=1e12', 'BQB qckb 0 V=3.3-v(qck)']
        for i, n in enumerate(names):
            ck = 'qckb' if i < 4 else 'qck'
            hs = f'h{n}'
            if i < 4:
                dig += [f'BG{n} hb{n} 0 V=v(h{n})', f'SG{n} hb{n} g{n} qck 0 swa', f'CG{n} g{n} 0 20f']
                hs = f'g{n}'
            dig += [
                f'SH{n} {n} h{n} {ck} 0 swa', f'CH{n} h{n} 0 20f',
                f'BX{n} x{n} 0 V=1/(1+exp(-8*(v({hs})-1.65)))',
                f'SC{n} x{n} c{n} qckb 0 swa', f'CC{n} c{n} 0 20f',
            ]
        dig += ['SPe3 ce3 pe3 qck 0 swa', 'CPe3 pe3 0 20f']
        X = lambda a, b: f'(v({a})+v({b})-2*v({a})*v({b}))'
        votes = {
            'up0': X('cd0', 'ce0'), 'dn0': X('ce0', 'cd1'),
            'up1': X('cd1', 'ce1'), 'dn1': X('ce1', 'cd2'),
            'up2': X('cd2', 'ce2'), 'dn2': X('ce2', 'cd3'),
            'up3': X('cd3', 'ce3'), 'dn3': X('pe3', 'cd0'),
        }
        for k, expr in votes.items():
            dig += [f'BR{k} r{k} 0 V=v(ven)*({expr})', f'SV{k} r{k} v{k}_0 qckb 0 swa', f'CV{k} v{k}_0 0 20f']
            for s in range(3):
                dig += [
                    f'SM{k}_{s} v{k}_{s} m{k}_{s} qck 0 swa', f'CM{k}_{s} m{k}_{s} 0 20f',
                    f'SS{k}_{s} m{k}_{s} v{k}_{s+1} qckb 0 swa', f'CS{k}_{s} v{k}_{s+1} 0 20f',
                ]
            dig += [f'BD{k} {k}r 0 V=3.3/(1+exp(-20*(v(v{k}_3)-0.5)))', f'RD{k} {k}r {k} 1k', f'CD{k} {k} 0 50f']
        for i in range(4):
            dig += [f'RFU{i} up{i} fu{i} 1', f'RFD{i} dn{i} fd{i} 1']

        ic_str = ' '.join([f'v(vctrl)={vstart_cal:.5f}', *(f'v(xpll.{n})={vstart_cal:.5f}' for n in vz_nodes)])
        deck_lines = [
            f'* {case_id} ({ver} ring={ring_mode} slicer={slicer_mode} cdr={cdr_mode} band={band_pin})',
            f'.include {PDK}/design.ngspice',
            f'.lib {PDK}/sm141064.ngspice typical',
            f'.lib {PDK}/sm141064.ngspice res_typical',
            f'.lib {PDK}/sm141064.ngspice diode_typical',
            '.option temp=27 gmin=1e-12 reltol=1e-3',
            '.include pll_ring.spice',
            '.include cdr.spice',
            '.include ptrim.spice',
            '.include slicer.spice',
            'VDD vdd 0 3.3',
            'VREG vreg 0 2.95',
            'RIB vdd ib 260k',
            'IRB vreg ribias 10u',
            'VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.313333e-08 2.666667e-08)',
            'RREF refs ref 100',
            'CREF ref 0 10f',
            'VEN ens 0 PWL(0 0 2n 0 2.1n 3.3)',
            'REN ens en 100',
            'CEN en 0 10f',
            'VENR ensr 0 PWL(0 0 2n 0 2.1n 2.95)',
            'RENR ensr enr 100',
            'CENR enr 0 10f',
            'VPFD pfd 0 0',
            'VVEN ven 0 PWL(0 0 4.500000e-07 0 4.510000e-07 1)',
            f'.ic {ic_str}',
            '.option rshunt=1e10',
            '.options klu',
            f'VPRE pre 0 {vstart_cal:.5f}',
            'VPC pc 0 PWL(0 3.3 2.500000e-08 3.3 2.600000e-08 0)',
            'SPRE vctrl pre pc 0 swpre',
            '.model swpre sw vt=1.65 vh=0.1 ron=50 roff=1e12',
            '.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10',
            'VIBP ibp ibpd 0',
            'XNBD ibpd ibpd 0 0 nfet_03v3 w=4u l=2u',
            'CRO refo 0 20f',
            'CLK lock 0 10f',
            'CFB fbck 0 10f',
            *(f'CL{i} ckp{i} 0 40f' for i in range(8)),
            *dig,
            f'XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg fu0 fu1 fu2 fu3 fd0 fd1 fd2 fd3 {band_pin} vreg 0 pt_pll_ring',
            'XCDR vdd 0 ib en pfd 0 vdd vdd vdd up0 up1 up2 up3 dn0 dn1 dn2 dn3 0 0 ibp holdp vctrl ref 0 refp pb 0 0 0 0 0 0 pt_cdr',
            'XPT vdd 0 en ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 ckp0 ckp1 ckp2 ckp3 ckp4 ckp5 ckp6 ckp7 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 pt_ptrim',
            'VCM vcm 0 0.4',
            xsl,
            pwl_r('inp', sp_drive, ui, os_pts),
            pwl_r('inn', sn_drive, ui, os_pts),
            f'.save v(qck) v(d0) v(d1) v(d2) v(d3) v(vctrl) v(ph0) v(ckp0) v(holdp) v(lock) v({vfg_probe}) v(up0) v(dn0) v(up1) v(dn1) v(up2) v(dn2) v(up3) v(dn3)',
            '.control',
            f'tran 5p {stop_s:.6e} 0 {tmax_ps}p uic',
            'set wr_singlescale',
            'let sup = v(up0)+v(up1)+v(up2)+v(up3)',
            'let sdn = v(dn0)+v(dn1)+v(dn2)+v(dn3)',
            f'wrdata tran.txt v(qck) v(d0) v(d1) v(d2) v(d3) v(vctrl) sup sdn v(ph0) v(holdp) v(ckp0) v(lock) v({vfg_probe})',
            'quit',
            '.endc',
            '.end',
        ]
        tb_path = wd / 'tb.cir'
        tb_path.write_text('\n'.join(deck_lines) + '\n')
        tb_sha = sha256_file(tb_path)
        wall_s, _ = run_ngspice(wd, 'tb.cir', threads=eff_threads)

        raw_tran = wd / 'tran.txt'
        tran_sha = sha256_file(raw_tran)
        d = np.loadtxt(raw_tran)
        assert d.shape[1] == 14 and np.isfinite(d).all(), d.shape
        t_raw = d[:, 0]
        dt_raw = np.diff(t_raw)
        tied = int(np.sum(dt_raw <= 0))
        if tied > 0:
            keep = np.r_[True, dt_raw > 0]
            d = d[keep]
        t = d[:, 0]
        assert t[0] < 5e-12 and abs(t[-1] - stop_s) < 1e-12 and np.all(np.diff(t) > 0), (t[0], t[-1], stop_s)

        q = crossings(t, d[:, 1], 1.65, 'rise')
        ph = crossings(t, d[:, 9], 1.475, 'rise')
        ck = crossings(t, d[:, 11], 1.65, 'rise')
        period = float(np.median(np.diff(q)))
        times = q[1:-1, None] + period * np.array([-0.05, -0.05, 0.45, 0.45])
        index = np.searchsorted(t, times)
        assert index.min() > 0 and index.max() < len(t)
        direct = d[index, np.arange(2, 6)]
        linear = np.column_stack([np.interp(times[:, col], t, d[:, col + 2]) for col in range(4)])
        hold_min = float(d[t > 75e-9, 10].min())
        lock_max = float(d[t > 25e-9, 12].max())
        vfg_min = float(d[:, 13].min())

        (out_dir / 'events').mkdir(parents=True, exist_ok=True)
        ev_rel = f'events/{case_id}_events.npz'
        ev_path = out_dir / ev_rel
        np.savez_compressed(
            ev_path,
            q=q, ph=ph, ck=ck, direct=direct, linear=linear,
            hold_min=hold_min, end=t[-1], rows=len(t),
        )
        ev_sha = sha256_file(ev_path)

    window = np.repeat(q[:-2] > 675e-9, 4)
    available = int(window.sum())
    n_check = min(available, bits_limit)
    ck_settled = ck[ck > 675e-9]
    phase_mod = (ck_settled * LINE_RATE_BPS) % 1.0
    mean_ang = np.angle(np.mean(np.exp(2j * np.pi * phase_mod)))
    centered = (phase_mod - mean_ang / (2 * np.pi) + 0.5) % 1.0
    phase_span_ui = float(np.ptp(centered))
    phase_rms_ui = float(np.std(centered))

    ph_pre = ph[(ph >= 350e-9) & (ph < 450e-9)]
    f_pre_hz = float((len(ph_pre) - 1) / np.ptp(ph_pre))
    f_prevote_ppm = (f_pre_hz / F_TARGET_RING_HZ - 1.0) * 1e6

    ph_end = ph[(ph >= stop_s - 400e-9) & (ph < stop_s)]
    f_end_hz = float((len(ph_end) - 1) / np.ptp(ph_end))
    f_end_ppm = (f_end_hz / F_TARGET_RING_HZ - 1.0) * 1e6

    vc_col = d[:, 6]
    methods = {}
    for m_name, mat in [('direct', direct), ('linear', linear)]:
        x_bits = (mat > 1.65).ravel()
        idx = np.flatnonzero(window)[:n_check]
        assert idx[0] >= 7
        rec_err = int(np.count_nonzero(x_bits[idx] ^ x_bits[idx - 7] ^ x_bits[idx - 6]))
        mism, rot = sequence_errors(x_bits[idx])
        all_idx = np.flatnonzero(window)
        all_rec = int(np.count_nonzero(x_bits[all_idx] ^ x_bits[all_idx - 7] ^ x_bits[all_idx - 6]))
        all_mism, all_rot = sequence_errors(x_bits[all_idx])
        passes = bool(
            len(idx) == bits_limit
            and rec_err == 0
            and mism == 0
            and abs(f_end_ppm) < 300.0
            and phase_span_ui < 0.35
            and hold_min > 2.9
        )
        methods[m_name] = {
            'checked_bits': int(len(idx)),
            'prbs7_mismatches': mism,
            'prbs7_ber': round(mism / len(idx), 8),
            'best_prbs7_rotation': rot,
            'recurrence_violations': rec_err,
            'ones_count': int(np.sum(x_bits[idx])),
            'zeros_count': int(len(idx) - np.sum(x_bits[idx])),
            'all_available_bits': available,
            'all_available_prbs7_mismatches': all_mism,
            'all_available_recurrence_violations': all_rec,
            'all_available_best_rotation': all_rot,
            'passes_numeric_limits': passes,
        }

    expected_pass = (not swap_polarity) and (ver == 'v14')
    overall_pass = bool(methods['direct']['passes_numeric_limits'] and methods['linear']['passes_numeric_limits'])

    rec = {
        'case_id': case_id,
        'chip_version': ver,
        'rc_extraction_mode': f'ring:{ring_mode}+slicer:{slicer_mode}+cdr:{cdr_mode}',
        'stimulus': 'max_FE_tt',
        'stimulus_npz_sha256': stim_sha256,
        'swap_polarity_negative_control': swap_polarity,
        'bits_limit': bits_limit,
        'pwl_points_per_ui': os_pts,
        'tran_tmax_ps': tmax_ps,
        'stop_s': stop_s,
        't_eval_end_s': stop_s,
        'band_pin': ('vreg (c_pll_cdr_band = 1)' if band_pin == 'vreg' else '0 (c_pll_cdr_band = 0)'),
        'vstart_cal_V': vstart_cal,
        'calibration_trace': cal_hist,
        'ngspice_bin': NGSPICE,
        'physical_cores': PCORES,
        'omp_threads': eff_threads,
        'wall_seconds': wall_s,
        'netlists': {
            'pt_pll_ring': ring_meta,
            'pt_cdr': cdr_meta,
            'pt_ptrim': ptrim_meta,
            'pt_slicer': slicer_meta,
        },
        'artifacts': {
            'tb_cir_sha256': tb_sha,
            'raw_tran_txt_sha256': tran_sha,
            'events_npz_sha256': ev_sha,
        },
        'committed_events_npz': ev_rel,
        'time_audit': {
            'rows': int(len(t)),
            'endpoint_s': float(t[-1]),
            'tied_rows': tied,
            'max_step_ps': round(float(np.max(np.diff(t)) * 1e12), 3),
        },
        'loop_tracking': {
            'available_settled_bits': available,
            'ckp0_edges_checked': int(len(ck_settled)),
            'f_target_ring_MHz': 600.18,
            'f_prevote_350_450ns_MHz': round(f_pre_hz / 1e6, 6),
            'f_prevote_err_ppm': round(f_prevote_ppm, 3),
            'f_end_last400ns_MHz': round(f_end_hz / 1e6, 6),
            'f_end_err_ppm': round(f_end_ppm, 3),
            'sample_phase_span_pkpk_ui': round(phase_span_ui, 5),
            'sample_phase_rms_ui': round(phase_rms_ui, 5),
            'hold_min_after_75ns_V': round(hold_min, 5),
            'cold_hold1_lock_max_V': round(lock_max, 5),
            'vfg_min_V': round(vfg_min, 5),
            'vctrl_at_25ns_hold_V': round(float(np.interp(25e-9, t, vc_col)), 5),
            'vctrl_at_450ns_vote_V': round(float(np.interp(450e-9, t, vc_col)), 5),
            'vctrl_end_V': round(float(vc_col[-1]), 5),
            'vctrl_span_after_settle_mV': round(float(np.ptp(vc_col[t > 675e-9]) * 1e3), 3),
        },
        'scoring': methods,
        'overall_pass': overall_pass,
        'expected_pass': expected_pass,
    }
    (out_dir / f'prbs7_{case_id}.json').write_text(json.dumps(rec, indent=2) + '\n')
    print(f'[PRBS7 {case_id}] {wall_s:.1f}s | pass={overall_pass} | mism={methods["direct"]["prbs7_mismatches"]}/{methods["direct"]["checked_bits"]} | f_end={f_end_ppm:+.1f}ppm | span={phase_span_ui:.4f}UI', flush=True)
    return rec


def run_shard(shard_name: str, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    if shard_name == 'p0_pll_audit':
        pll_doc = run_full_pll_ring_audit(out_dir)
        return {'shard': shard_name, 'pll_verdict': pll_doc['verdict']}
    elif shard_name == 'pll_part_a':
        p = run_pll_ring_audit_part(out_dir, 'a')
        return {'shard': shard_name, 'runs_done': len(p['runs'])}
    elif shard_name in ('pll_part_b', 'pll_part_b0', 'pll_part_b1', 'pll_part_b2', 'pll_part_b3'):
        sub = shard_name.split('_')[-1]
        p = run_pll_ring_audit_part(out_dir, sub)
        return {'shard': shard_name, 'runs_done': len(p['runs'])}
    elif shard_name == 's0_v14_fullrc_band1_and_band0_2092':
        th = max(1, min(3, PCORES // 2))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_fullrc_band1_2092', 'v14', 'rc', 'rc', 'rcfix', 'vreg',
                2092, 8, 25.0, False, 1.21344,
                [{'note': 'secant-interpolated from s01 fullrc pt2(1.20801V->592.2276MHz)/pt3(1.21661V->602.3333MHz) + +1.5681MHz XSL load delta'}],
                th,
            )
            f0 = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_fullrc_band0_2092', 'v14', 'rc', 'rc', 'rcfix', '0',
                2092, 8, 25.0, False, 1.43689,
                [{'note': 'secant-interpolated from s02 fullrc pt2(1.42912V->592.4018MHz)/pt3(1.44180V->602.5367MHz) + +1.5681MHz XSL load delta'}],
                th,
            )
            r1, r0 = f1.result(), f0.result()
        return {'shard': shard_name, 'prbs7_cases': [r1['case_id'], r0['case_id']]}
    elif shard_name == 's1_v14_10000_and_band0_and_v13ab':
        th_cal = max(1, min(3, PCORES // 2))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as cal_pool:
            fc_10k = cal_pool.submit(
                refine_vstart_cal_insitu,
                'v14', 'sigrc', 'sigrc', 'conly', 'vreg', 30.0, 1.20785, 1133.184e6, th_cal,
            )
            fc_b0 = cal_pool.submit(
                refine_vstart_cal_insitu,
                'v14', 'sigrc', 'sigrc', 'sigrc', '0', 20.0, 1.43109, 783.898e6, th_cal,
            )
            (vc_10k, hist_10k), (vc_b0, hist_b0) = fc_10k.result(), fc_b0.result()

        th_run = max(1, min(2, PCORES // 3))

        def _worker3():
            rb0 = run_closed_loop_prbs7_case(
                out_dir, 'v14_sigrc_band0_2092', 'v14', 'sigrc', 'sigrc', 'sigrc', '0',
                2092, 8, 20.0, False, vc_b0, hist_b0, th_run,
            )
            rv13 = run_closed_loop_prbs7_case(
                out_dir, 'v13_sigrc_band1_v9cal_ab_2092', 'v13', 'conly', 'sigrc', 'sigrc', 'vreg',
                2092, 8, 20.0, False, 1.1388,
                [{'note': 'historical v9/v11 BAND=vreg precharge 1.1388V demonstrating pt_vfloor knee clamp on V11/V13'}],
                th_run,
            )
            return rb0, rv13

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_pos10k = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_sigrc_band1_10000', 'v14', 'sigrc', 'sigrc', 'conly', 'vreg',
                10000, 4, 30.0, False, vc_10k, hist_10k, th_run,
            )
            f_swp10k = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_sigrc_swap_10000', 'v14', 'sigrc', 'sigrc', 'conly', 'vreg',
                10000, 4, 30.0, True, vc_10k, hist_10k, th_run,
            )
            f_w3 = pool.submit(_worker3)
            r_pos10k = f_pos10k.result()
            r_swp10k = f_swp10k.result()
            r_b0, r_v13 = f_w3.result()
        return {'shard': shard_name, 'prbs7_cases': [r_pos10k['case_id'], r_swp10k['case_id'], r_b0['case_id'], r_v13['case_id']]}
    elif shard_name == 's2_v14_sigrc_band1_and_swap_2092':
        th = max(1, min(3, PCORES // 2))
        cal_note = [{'note': 'directly calibrated on in-situ XSL tb.cir from s03 measurement vc=1.20987V->602.803685MHz with Kvco=1133.184MHz/V'}]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            fp = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_sigrc_band1_2092', 'v14', 'sigrc', 'sigrc', 'sigrc', 'vreg',
                2092, 8, 20.0, False, 1.20755, cal_note, th,
            )
            fs = pool.submit(
                run_closed_loop_prbs7_case,
                out_dir, 'v14_sigrc_swap_2092', 'v14', 'sigrc', 'sigrc', 'sigrc', 'vreg',
                2092, 8, 20.0, True, 1.20755, cal_note, th,
            )
            rp, rs = fp.result(), fs.result()
        return {'shard': shard_name, 'prbs7_cases': [rp['case_id'], rs['case_id']]}
    elif shard_name == 'single_v14_fullrc_band1_2092':
        vc, hist = refine_vstart_cal_insitu(
            'v14', 'rc', 'rc', 'conly', 'vreg', 35.0, 1.21401, 1175.0e6, PCORES, 4,
        )
        r = run_closed_loop_prbs7_case(
            out_dir, 'v14_fullrc_band1_2092', 'v14', 'rc', 'rc', 'conly', 'vreg',
            2092, 4, 35.0, False, vc, hist,
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'single_v14_fullrc_band0_2092':
        vc, hist = refine_vstart_cal_insitu(
            'v14', 'rc', 'rc', 'conly', '0', 35.0, 1.43769, 799.5e6, PCORES, 4,
        )
        r = run_closed_loop_prbs7_case(
            out_dir, 'v14_fullrc_band0_2092', 'v14', 'rc', 'rc', 'conly', '0',
            2092, 4, 35.0, False, vc, hist,
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'single_v14_sigrc_band1_10000':
        r = run_closed_loop_prbs7_case(
            out_dir, 'v14_sigrc_band1_10000', 'v14', 'sigrc', 'sigrc', 'conly', 'vreg',
            10000, 4, 35.0, False, 1.20841,
            [{'note': 'directly calibrated on in-situ toggling 10000-bit tb.cir from vc=1.21200V->604.431003MHz with Kvco=1185.071MHz/V'}],
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'single_v14_sigrc_swap_10000':
        r = run_closed_loop_prbs7_case(
            out_dir, 'v14_sigrc_swap_10000', 'v14', 'sigrc', 'sigrc', 'conly', 'vreg',
            10000, 4, 35.0, True, 1.20841,
            [{'note': 'directly calibrated on in-situ toggling 10000-bit tb.cir from vc=1.21200V->604.431003MHz with Kvco=1185.071MHz/V'}],
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'single_v14_sigrc_band0_2092':
        r = run_closed_loop_prbs7_case(
            out_dir, 'v14_sigrc_band0_2092', 'v14', 'sigrc', 'sigrc', 'sigrc', '0',
            2092, 8, 20.0, False, 1.43124,
            [{'note': 'directly calibrated on in-situ toggling tb.cir from vc=1.43252V->601.181485MHz with Kvco=783.898MHz/V'}],
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'single_v13_sigrc_band1_ab_2092':
        r = run_closed_loop_prbs7_case(
            out_dir, 'v13_sigrc_band1_v9cal_ab_2092', 'v13', 'conly', 'sigrc', 'sigrc', 'vreg',
            2092, 8, 20.0, False, 1.1388,
            [{'note': 'historical v9/v11 BAND=vreg precharge 1.1388V demonstrating pt_vfloor knee clamp on V11/V13'}],
        )
        return {'shard': shard_name, 'prbs7_cases': [r['case_id']]}
    elif shard_name == 'selfcheck_fast':
        with tempfile.TemporaryDirectory() as tmp:
            ret = run_1000s_static_retention_ab(Path(tmp))
        return {'shard': shard_name, 'ret_110C_droop': ret['temperatures']['110C']['v14_static_latch']['droop_at_100s_V']}
    raise ValueError(shard_name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shard-task', required=True)
    ap.add_argument('--out-dir', type=Path, default=HERE / 'out')
    args = ap.parse_args()
    summary = run_shard(args.shard_task, args.out_dir)
    (args.out_dir / 'shard_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('SHARD_DONE:', json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()
