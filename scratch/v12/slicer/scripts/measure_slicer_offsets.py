import subprocess, sys, json, re
import numpy as np
from pathlib import Path

pdk_lib = '/Users/rwalters/pdks/pdk-root/gf180mcuD/libs.tech/ngspice/sm141064.ngspice'
design_inc = '/Users/rwalters/pdks/pdk-root/gf180mcuD/libs.tech/ngspice/design.ngspice'
ngspice_bin = '/Users/rwalters/.local/bin/ngspice'

def get_ports(netfile, subname='pt_slicer'):
    lines = []
    for l in Path(netfile).read_text().splitlines():
        if l.startswith('+') and lines: lines[-1] += ' ' + l[1:]
        else: lines.append(l)
    for l in lines:
        if l.lower().startswith(f'.subckt {subname.lower()} '):
            return l.split()[2:]
    raise RuntimeError(f'subckt {subname} not found in {netfile}')

def run_offset_ramp(netfile, workdir, cm=0.45, f_ring=600e6, vdd=3.3, corner='typical', temp=27, lo=-0.12, hi=0.04, n_cycles=160, trims=None):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    ports = get_ports(netfile)
    trims = trims or {}
    P = 1.0 / f_ring
    tr = P / 40.0
    t_end = n_cycles * P
    m = dict(VDD_WIRE_SW='vdd', VSS='0', slicer_en='en', SL_P='inp', SL_N='inn', QCK='qck',
             D0='d0', E0='e0', D1='d1', E1='e1', D2='d2', E2='e2', D3='d3', E3='e3')
    m.update({f'CKP{k}': f'ckp{k}' for k in range(8)})
    for p in ports:
        if p.startswith('trim_'):
            _, s, b = p.split('_')
            m[p] = 'vdd' if b in trims.get(s, ()) else '0'
        elif p.startswith('vsel_'):
            m[p] = '0'
        elif p in ('VTAP', 'VTAN', 'VTBP', 'VTBN'):
            m[p] = 'vtdac'
    conns = ' '.join(m[p] for p in ports)
    ck_lines = [f'Vck{k} ckp{k} 0 PULSE(0 {vdd} {1e-9 + k * P / 8:.6e} {tr:.4e} {tr:.4e} {P/2 - tr:.6e} {P:.6e})' for k in range(8)]
    deck = '\n'.join([
        f'* Slicer offset ramp cm={cm} f_ring={f_ring}',
        f'.include "{design_inc}"',
        f'.lib "{pdk_lib}" {corner}',
        f'.lib "{pdk_lib}" diode_{corner}',
        f'.include "{netfile}"',
        f'.temp {temp}',
        '.options klu method=gear reltol=1e-3',
        f'VDD vdd 0 {vdd}',
        f'VEN en 0 PWL(0 0 0.5n {vdd})',
        'VVTDAC vtdac 0 0.8',
        *ck_lines,
        f'VIP inp 0 PWL(0 {cm + lo/2:.6f} {t_end:.6e} {cm + hi/2:.6f})',
        f'VIN inn 0 PWL(0 {cm - lo/2:.6f} {t_end:.6e} {cm - hi/2:.6f})',
        f'XSL {conns} pt_slicer',
        '.control',
        f'tran 20p {t_end:.6e}',
        'set wr_singlescale',
        'wrdata tran.txt v(d0) v(e0) v(d1) v(e1) v(d2) v(e2) v(d3) v(e3)',
        'quit',
        '.endc',
        '.end',
    ]) + '\n'
    (workdir / 'tb.cir').write_text(deck)
    env = dict(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    import os
    full_env = {**os.environ, **env}
    r = subprocess.run([ngspice_bin, '-b', 'tb.cir', '-o', 'tb.log'], cwd=workdir, env=full_env, capture_output=True, text=True)
    if r.returncode != 0 or not (workdir / 'tran.txt').exists():
        raise RuntimeError(f'ngspice failed: {(workdir / "tb.log").read_text()[-1500:]}')
    d = np.loadtxt(workdir / 'tran.txt')
    t = d[:, 0]
    samplers = ('d0', 'e0', 'd1', 'e1', 'd2', 'e2', 'd3', 'e3')
    out = {}
    for col, s in enumerate(samplers, 1):
        y = d[:, col] - vdd / 2
        # find first and last rising transition after 3 cycles
        ups = np.flatnonzero((t[:-1] > 3 * P) & (y[:-1] < 0) & (y[1:] >= 0))
        if len(ups):
            t_first = t[ups[0]]
            t_last = t[ups[-1]]
            v_first = 1e3 * (lo + (hi - lo) * t_first / t_end)
            v_last  = 1e3 * (lo + (hi - lo) * t_last / t_end)
            out[s] = round(0.5 * (v_first + v_last), 2)
        else:
            out[s] = None
    d_vals = [out[f'd{k}'] for k in range(4) if out[f'd{k}'] is not None]
    e_vals = [out[f'e{k}'] for k in range(4) if out[f'e{k}'] is not None]
    out['mean_d_mV'] = round(float(np.mean(d_vals)), 2) if d_vals else None
    out['mean_e_mV'] = round(float(np.mean(e_vals)), 2) if e_vals else None
    out['d_vs_e_split_mV'] = round(float(np.mean(d_vals) - np.mean(e_vals)), 2) if (d_vals and e_vals) else None
    return out

v11_rc = '/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger/projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer.rc.spice'
v11_sch = '/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger/projects/programmable_transceiver_platform/analog/wired_rx/slicer.spice'

res_sch = run_offset_ramp(v11_sch, '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/off_v11_sch', cm=0.45, f_ring=600e6, lo=-0.04, hi=0.04, n_cycles=80)
print('V11 schematic (CM=0.45V, 600MHz):', json.dumps(res_sch))
res_rc_045 = run_offset_ramp(v11_rc, '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/off_v11_rc045', cm=0.45, f_ring=600e6, lo=-0.10, hi=0.02, n_cycles=120)
print('V11 R+C (CM=0.45V, 600MHz):', json.dumps(res_rc_045))
res_rc_100 = run_offset_ramp(v11_rc, '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/off_v11_rc100', cm=1.00, f_ring=600e6, lo=-0.10, hi=0.02, n_cycles=120)
print('V11 R+C (CM=1.00V, 600MHz):', json.dumps(res_rc_100))
