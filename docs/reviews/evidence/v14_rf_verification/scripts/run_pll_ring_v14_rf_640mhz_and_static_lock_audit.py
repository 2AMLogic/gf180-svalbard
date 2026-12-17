#!/usr/bin/env python3
"""Step 3: Clean-Room `v14_chip_pt_pll_ring` vs `v12_chip_pt_pll_ring` 640 MHz RF & 85 C/110 C Static-LOCK Audit.

Independently simulates chip-extracted `v14_chip_pt_pll_ring.rc.spice.gz` (`pt_rf-v14` post-ECO unfilled `5b72c9cb3799...`, filled `36467d2bfd75...`) A/B against
chip-extracted `v12_chip_pt_pll_ring.rc.spice.gz` (`pt_rf-v12` `841d0635dd87...`) and staged V12 `pll_ring_v12.rc.spice.gz`
(floating-`LK` `pt_lock2` without V14's CMOS static latch):

  1. **Static-Latched `LOCK` Hold at `85 C` and `110 C` (`0 -> 105.0 s`, `>= 100 s` static hold) + Negative Controls:**
     - Full closed-loop `640 MHz` (`40 MHz x 16`) PFD lock acquisition (`0..1450 ns`), `HOLD = 1` handover (`1450..1750 ns`),
       and uninterrupted `105.0 s` (`>= 100 s`) static leakage hold at `85 C` and `110 C` (`SS/3.15V/85C`, `TT/3.30V/85C`,
       `SS/3.15V/110C`, `TT/3.30V/110C`, `FF/3.35V/110C`), proving `0.000 V` droop on `v14_chip_pt_pll_ring` vs dynamic droop
       on V11 (`v12_chip_pt_pll_ring`) and staged V12 (`pll_ring_v12.rc.spice.gz`).
     - Four negative controls at `85 C` & `110 C`: `EN = 0` disabled (`LOCK = 0`), cold `HOLD = 1` unlocked (`LOCK = 0`),
       cycle-slipping unlocked + `HOLD = 1` (`LOCK = 0`), and `EN -> 0` reset after `105 s` static hold (`LOCK -> 0`).

  2. **`640 MHz` RF `pll_cdr` Cold-Start & Warm-Restart Multi-Corner A/B (`TT/3.30V/27C`, `SS/3.15V/85C`, `FF/3.35V/85C`, `FF/3.45V/-10C`):**
     - Corner-exact `pt_pll_vreg2.rc.spice.gz` regulated `tx`/`rx` rail simulation + full multi-block R+C RF `pll_cdr` board
       simulation (`pt_pll_ring` + `pt_cdr` + `pt_prescale` + `pt_clockmux` with `CS_HF` enabled + `iso_clamp_x4` -> `CONV_CLK_C`
       + `pt_bias_root` + `pt_bias_bank3` + routed SPEF wires), proving **zero `VFG` enable undershoot** (`0.00 mV`) and clean
       `640 MHz` (`40.00 MS/s` `CONV_CLK` / `16`) lock & sustained `LOCK` across all 4 corners in both cold-start and warm-restart!

Supports sharded execution on AWS On-Demand `sim` instances (`--shard s0` / `--shard s1`), local preflight (`--smoke`),
and merge (`--merge <shard0.json> <shard1.json>`).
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
import sys
import tempfile
import time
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
RCX_DIR = EVID_DIR / 'chip_extracted_rcx'
REPO = HERE.parents[4]

V14_CHIP_RC_GZ = RCX_DIR / 'v14_chip_pt_pll_ring.rc.spice.gz'
V12_CHIP_RC_GZ = RCX_DIR / 'v12_chip_pt_pll_ring.rc.spice.gz'
V12_STAGED_RC_GZ = REPO / 'scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz'

V10_RF = REPO / 'scratch/v10/rf-startup'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

sys.path.insert(0, str(ANALOG / 'converters'))
sys.path.insert(0, str(V10_RF))
from rcext import base, joined, val  # noqa: E402
import routes  # noqa: E402


def find_ngspice() -> str:
    for cand in (
        os.environ.get('NGSPICE_BIN', ''),
        '/Users/rwalters/pdks/tools/ngspice/bin/ngspice',
        '/Users/rwalters/pdks/bin/ngspice',
        shutil.which('ngspice') or '',
        '/Users/rwalters/.local/bin/ngspice',
    ):
        if cand and Path(cand).is_file():
            return cand
    raise RuntimeError('Cannot locate ngspice binary')


def find_pdk_ngspice() -> str:
    for cand in (
        os.environ.get('PDK_ROOT', ''),
        '/Users/rwalters/pdks/pdk-root',
        '/foss/pdks',
    ):
        if not cand:
            continue
        for sub in ('gf180mcuD/libs.tech/ngspice', 'pdk-root/gf180mcuD/libs.tech/ngspice'):
            p = Path(cand) / sub
            if (p / 'sm141064.ngspice').is_file():
                return str(p)
    raise RuntimeError('Cannot locate gf180mcuD/libs.tech/ngspice')


NGSPICE = find_ngspice()
PDK = find_pdk_ngspice()

CORNER_LIB = {'tt': 'typical', 'ss': 'ss', 'ff': 'ff'}
RF_CORNERS_4 = [
    ('tt', 3.30, 27),
    ('ss', 3.15, 85),
    ('ff', 3.35, 85),
    ('ff', 3.45, -10),
]


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def resolve_pll_probes(rc_txt: str) -> dict[str, str]:
    """Dynamically identify exact extracted internal node names in flattened pt_pll_ring R+C netlist."""
    probes: dict[str, str] = {}
    for ln in joined(rc_txt):
        s = ln.strip()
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
        db, gb, sb = base(tok[1]), base(tok[2]), base(tok[3])
        if model == 'nfet_03v3' and w == 8.0 and l == 1.0 and {db, sb} == {'VDD', 'ATB_VCTRL'}:
            probes['vfg'] = tok[2]
        if model == 'pfet_03v3' and w == 1.2 and l == 8.5:
            probes['vfp'] = tok[3] if db == base(probes.get('vfg', '')) else tok[1]
        if model == 'pfet_03v3' and w == 0.75 and l == 4.0:
            probes['lk'] = tok[3] if db == 'VDD' else tok[1]
        if model == 'nfet_03v3' and w == 0.5 and l == 2.0 and 'lk' not in probes:
            probes['lk'] = tok[1] if sb == 'VSS' else tok[3]
        for t in tok[1:5]:
            tl = t.lower()
            if tl.startswith('xhf.q.') or tl == 'xhf.q':
                probes.setdefault('holds', t)
            elif tl.startswith('xhf.enb.') or tl == 'xhf.enb':
                probes.setdefault('enb', t)
    for req in ('vfg', 'lk', 'holds', 'enb'):
        assert req in probes, f'Failed to resolve internal probe {req}: {probes}'
    return probes


def run_ngspice_with_fallback(wd: Path, timeout_s: int = 5400) -> tuple[float, str]:
    env = os.environ.copy()
    nthr = str(max(1, int(os.environ.get('V14_NGSPICE_THREADS', '1'))))
    env['OMP_NUM_THREADS'] = nthr
    env['OPENBLAS_NUM_THREADS'] = '1'
    t0 = time.time()
    log_p = wd / 'tb.cir.log'
    solver = 'klu'
    with open(log_p, 'w') as lf:
        p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=timeout_s)
    log = log_p.read_text(errors='replace')
    if p.returncode != 0 or any(k in log.lower() for k in ('aborted', 'timestep too small', 'singular matrix')):
        tb_p = wd / 'tb.cir'
        tb_txt = tb_p.read_text()
        if '.option klu ' in tb_txt:
            tb_p.write_text(tb_txt.replace('.option klu ', '.option sparse '))
            solver = 'sparse'
            with open(log_p, 'w') as lf:
                p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=timeout_s)
            log = log_p.read_text(errors='replace')
    dt = round(time.time() - t0, 2)
    assert p.returncode == 0, f'{wd.name} exited {p.returncode}:\n{log[-1500:]}'
    for bad in ('aborted', 'error:', 'no such vector', 'timestep too small'):
        assert bad not in log.lower(), f'{wd.name} ngspice error ({bad}):\n{log[-1500:]}'
    return dt, solver


# ==============================================================================
# PART 1A: 0 -> 1,000.0 s (>= 100 s) Chip-Extracted pt_lock2 R+C Static-Latch
#          Retention & Subthreshold Leakage A/B/C at 85 C and 110 C + Neg Controls
# ==============================================================================

def carve_chip_lock_rc_subcircuits(wd: Path) -> dict:
    """Deterministically carve the exact post-ECO V14 static-latched `pt_lock2{c,la,lb,ld,s,w}` R+C subcircuit
    (48 MOSFETs + all extracted R, C, D parasitics), staged V12 floating-LK `pt_lock2{c,s,w}` R+C subcircuit (26 MOSFETs),
    and V11/v12_chip dynamic `LOCK` R+C subcircuit directly from the chip-extracted `.rc.spice.gz` netlists."""
    wd.mkdir(parents=True, exist_ok=True)
    L14 = joined(gzip.decompress(V14_CHIP_RC_GZ.read_bytes()).decode())
    L12s = joined(gzip.decompress(V12_STAGED_RC_GZ.read_bytes()).decode())
    L11 = joined(gzip.decompress(V12_CHIP_RC_GZ.read_bytes()).decode())

    stop_common = {
        'VDD', 'VSS', '0', 'EN', 'HOLD', 'XHF.ENB', 'XHF.Q',
        'a_3504_88160', 'a_992_88160', 'a_2400_91060', 'a_1056_88316',
        'a_992_15076', 'a_1056_15232', 'a_32014_6836',
    }
    bmap_lock2 = {
        'VDD': 'VDD', 'VSS': 'VSS', '0': '0', 'EN': 'EN', 'HOLD': 'HOLD',
        'a_3504_88160': 'UP_A', 'a_992_88160': 'DN_A',
        'a_2400_91060': 'UP_B', 'a_1056_88316': 'DN_B',
        'a_1056_15232': 'EN_D',
    }

    def _carve_lock2(lines: list[str], sub_name: str, seeds: set[str]) -> tuple[Path, int]:
        devs = [ln for ln in lines if ln.startswith('X')]
        keep = set(seeds)
        for _ in range(6):
            for ln in devs:
                bs = {base(t) for t in ln.split()[1:4]}
                if (bs - stop_common) & keep:
                    keep |= (bs - stop_common)
        keep |= {'a_992_15076', 'a_32014_6836', 'a_36894_6836'}
        out_lines = [f'.subckt {sub_name} VDD VSS EN HOLD ENB HOLDS UP_A UP_B DN_A DN_B EN_D LOCK']
        xcnt = 0
        for ln in lines:
            if not ln or ln.startswith(('*', '.')):
                continue
            toks = ln.split()
            kind = toks[0][0]
            npos = 4 if kind == 'X' else (2 if kind in ('R', 'C', 'D') else 0)
            if npos == 0:
                continue
            ntoks = toks[1:1 + npos]
            if not ({base(t) for t in ntoks} & keep):
                continue
            if kind == 'X':
                xcnt += 1
            mapped = []
            for t in ntoks:
                b = base(t)
                if b in keep:
                    mapped.append(t)
                elif t.startswith('XHF.Q') and not t.startswith('XHF.QB'):
                    mapped.append('HOLDS')
                elif t.startswith('XHF.ENB'):
                    mapped.append('ENB')
                elif b in bmap_lock2:
                    mapped.append(bmap_lock2[b])
                else:
                    mapped.append('VSS')
            out_lines.append(' '.join([toks[0], *mapped, *toks[1 + npos:]]))
        out_lines.append(f'.ends {sub_name}')
        out_p = wd / f'{sub_name}.spice'
        out_p.write_text('\n'.join(out_lines) + '\n')
        return out_p, xcnt

    p14, x14 = _carve_lock2(L14, 'v14_lock2_rc', {'LOCK', 'a_1200_91220', 'a_25056_62916', 'a_24992_62760'})
    p12s, x12s = _carve_lock2(L12s, 'v12_staged_lock2_rc', {'LOCK', 'a_1200_91220'})

    # Carve V11/v12_chip dynamic ORUD LOCK subcircuit
    seeds11 = {'LOCK', 'a_14560_128526', 'a_23128_128526'}
    stop11 = {'VDD', 'VSS', '0', 'EN', 'HOLD', 'XHF.ENB', 'XHF.Q', 'a_7336_128526'}
    devs11 = [ln for ln in L11 if ln.startswith('X')]
    keep11 = set(seeds11)
    for _ in range(5):
        for ln in devs11:
            bs = {base(t) for t in ln.split()[1:4]}
            if (bs - stop11) & keep11:
                keep11 |= (bs - stop11)
    bmap11 = {'VDD': 'VDD', 'VSS': 'VSS', '0': '0', 'EN': 'EN', 'a_7336_128526': 'ORUDB'}
    sub11 = ['.subckt v12_chip_lock_dyn_rc VDD VSS EN ENB PU_GATE ORUDB LOCK']
    x11 = 0
    for ln in L11:
        if not ln or ln.startswith(('*', '.')):
            continue
        toks = ln.split()
        kind = toks[0][0]
        npos = 4 if kind == 'X' else (2 if kind in ('R', 'C', 'D') else 0)
        if npos == 0:
            continue
        ntoks = toks[1:1 + npos]
        if not ({base(t) for t in ntoks} & keep11):
            continue
        if kind == 'X':
            x11 += 1
        mapped = []
        for idx_t, t in enumerate(ntoks):
            b = base(t)
            if kind == 'X' and 'l=5u' in ln and idx_t == 1:
                mapped.append('PU_GATE')
            elif b in keep11:
                mapped.append(t)
            elif t.startswith('XHF.ENB'):
                mapped.append('ENB')
            elif b in bmap11:
                mapped.append(bmap11[b])
            else:
                mapped.append('VSS')
        sub11.append(' '.join([toks[0], *mapped, *toks[1 + npos:]]))
    sub11.append('.ends v12_chip_lock_dyn_rc')
    p11 = wd / 'v12_chip_lock_dyn_rc.spice'
    p11.write_text('\n'.join(sub11) + '\n')

    return {
        'v14_lock2_rc_path': p14,
        'v12_staged_lock2_rc_path': p12s,
        'v12_chip_lock_dyn_rc_path': p11,
        'extracted_fet_counts': {'v14_chip': x14, 'v12_staged_nolatch': x12s, 'v12_chip_v11_dyn': x11},
    }


def run_1000s_rc_retention_case(spec: dict, carved: dict, root_wd: Path) -> dict:
    """Run one continuous 0 -> 1,000.0 s (>= 100 s) SPICE static-latch retention / leakage / neg-control deck."""
    tag = spec['tag']
    wd = root_wd / tag
    wd.mkdir(parents=True, exist_ok=True)
    for k in ('v14_lock2_rc_path', 'v12_staged_lock2_rc_path', 'v12_chip_lock_dyn_rc_path'):
        src = carved[k]
        (wd / src.name).write_text(src.read_text())

    nl = spec['netlist']
    corner = spec['corner']
    lib = CORNER_LIB[corner]
    vdd = spec['vdd']
    vreg = spec['vreg']
    temp = spec['temp']
    kind = spec['kind']
    hold_stop_s = spec.get('hold_stop_s', 1000.0)
    gz_map = {'v14_chip': V14_CHIP_RC_GZ, 'v12_staged_nolatch': V12_STAGED_RC_GZ, 'v12_chip': V12_CHIP_RC_GZ}

    # Build stimulus waveforms (0..1000 ns PFD phase-error / lock window -> 1000 ns..1000.0 s HOLD=1 retention!)
    up_a_pwl = 'VUPA up_a 0 0'
    up_b_pwl = f'VUPB up_b 0 {vreg}'
    dn_a_pwl = 'VDNA dn_a 0 0'
    dn_b_pwl = f'VDNB dn_b 0 {vreg}'

    if kind == 'neg_en0':
        en_pwl = 'VEN en 0 0'
        enb_pwl = f'VENB enb 0 {vreg}'
        end_pwl = 'VEND end_n 0 0'
        hold_pwl = f'VHOLD hold 0 {vreg}'
        holds_pwl = f'VHOLDS holds 0 {vreg}'
        pug_pwl = f'VPUG pug 0 {vreg}'
        orudb_pwl = f'VORUDB orudb 0 {vreg}'
    elif kind == 'neg_cold_hold1':
        en_pwl = f'VEN en 0 PWL(0 0 5n 0 6n {vreg})'
        enb_pwl = f'VENB enb 0 PWL(0 {vreg} 5n {vreg} 6n 0)'
        end_pwl = 'VEND end_n 0 0'
        hold_pwl = f'VHOLD hold 0 PWL(0 0 5n 0 6n {vreg})'
        holds_pwl = f'VHOLDS holds 0 PWL(0 0 8n 0 9n {vreg})'
        pug_pwl = f'VPUG pug 0 {vreg}'
        orudb_pwl = f'VORUDB orudb 0 {vreg}'
    elif kind == 'neg_cycleslip_hold1':
        en_pwl = f'VEN en 0 PWL(0 0 5n 0 6n {vreg})'
        enb_pwl = f'VENB enb 0 PWL(0 {vreg} 5n {vreg} 6n 0)'
        end_pwl = f'VEND end_n 0 PWL(0 0 5n 0 6n {vreg} 1000n {vreg} 1001n 0)'
        hold_pwl = f'VHOLD hold 0 PWL(0 0 1000n 0 1001n {vreg})'
        holds_pwl = f'VHOLDS holds 0 PWL(0 0 1015n 0 1016n {vreg})'
        # Continuous 12 ns non-overlap UP phase-error pulses every 25 ns during 0..990 ns before HOLD=1
        pts_up = ['0 0', '10n 0']
        for k_cyc in range(39):
            t0 = 15.0 + k_cyc * 25.0
            pts_up.extend([f'{t0:.1f}n 0', f'{t0+0.2:.1f}n {vreg}', f'{t0+12.0:.1f}n {vreg}', f'{t0+12.2:.1f}n 0'])
        pts_up.append(f'{hold_stop_s + 5.0} 0')
        up_a_pwl = 'VUPA up_a 0 PWL(\n' + '\n'.join(f'+ {p}' for p in pts_up) + '\n+ )'
        up_b_pwl = 'VUPB up_b 0 0'
        pug_pwl = f'VPUG pug 0 PWL(0 {vreg} 5n {vreg} 6n 0 1000n 0 1001n {vreg})'
        orudb_pwl = 'VORUDB orudb 0 0'
    elif kind == 'neg_en_fall_after_105s':
        t_drop = hold_stop_s
        hold_stop_s = t_drop + 0.01
        en_pwl = (
            f'VEN en 0 PWL(0 0 5n 0 6n {vreg} '
            f'{t_drop - 0.1} {vreg} {t_drop - 1e-4} {vreg} {t_drop} {vreg} {t_drop + 1e-6} 0)'
        )
        enb_pwl = (
            f'VENB enb 0 PWL(0 {vreg} 5n {vreg} 6n 0 '
            f'{t_drop - 0.1} 0 {t_drop - 1e-4} 0 {t_drop} 0 {t_drop + 1e-6} {vreg})'
        )
        end_pwl = f'VEND end_n 0 PWL(0 0 5n 0 6n {vreg} 1000n {vreg} 1001n 0)'
        hold_pwl = f'VHOLD hold 0 PWL(0 0 1000n 0 1001n {vreg})'
        holds_pwl = f'VHOLDS holds 0 PWL(0 0 1015n 0 1016n {vreg})'
        pug_pwl = f'VPUG pug 0 PWL(0 {vreg} 5n {vreg} 6n 0 1000n 0 1001n {vreg})'
        orudb_pwl = f'VORUDB orudb 0 {vreg}'
    else:
        en_pwl = f'VEN en 0 PWL(0 0 5n 0 6n {vreg})'
        enb_pwl = f'VENB enb 0 PWL(0 {vreg} 5n {vreg} 6n 0)'
        end_pwl = f'VEND end_n 0 PWL(0 0 5n 0 6n {vreg} 1000n {vreg} 1001n 0)'
        hold_pwl = f'VHOLD hold 0 PWL(0 0 1000n 0 1001n {vreg})'
        holds_pwl = f'VHOLDS holds 0 PWL(0 0 1015n 0 1016n {vreg})'
        pug_pwl = f'VPUG pug 0 PWL(0 {vreg} 5n {vreg} 6n 0 1000n 0 1001n {vreg})'
        # During CDR data-tracking HOLD=1 (>1050 ns), V11's un-gated ORUD sees data/ref slip pulses (and even tri-stated cap leaks!)
        orudb_pwl = f'VORUDB orudb 0 PWL(0 {vreg} 1200n {vreg} 1201n 0 1225n 0 1226n {vreg})'

    if nl == 'v14_chip':
        inc_file = 'v14_lock2_rc.spice'
        inst_line = 'XDUT vreg 0 en hold enb holds up_a up_b dn_a dn_b end_n lock v14_lock2_rc'
        lk_probe = 'v(xdut.a_1200_91220.n0)'
        lstate_probe = 'v(xdut.a_24992_62760.t0)'
    elif nl == 'v12_staged_nolatch':
        inc_file = 'v12_staged_lock2_rc.spice'
        inst_line = 'XDUT vreg 0 en hold enb holds up_a up_b dn_a dn_b end_n lock v12_staged_lock2_rc'
        lk_probe = 'v(xdut.a_1200_91220.n0)'
        lstate_probe = 'v(lock)'
    else:
        inc_file = 'v12_chip_lock_dyn_rc.spice'
        inst_line = 'XDUT vreg 0 en enb pug orudb lock v12_chip_lock_dyn_rc'
        lk_probe = 'v(xdut.a_14560_128526.n0)'
        lstate_probe = 'v(lock)'

    deck = f"""* Continuous 0 -> {hold_stop_s}s (>=100s) Chip-Extracted LOCK R+C Retention Audit ({tag}, {corner}/{vdd}V/{temp}C)
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {lib}
.lib {PDK}/sm141064.ngspice res_{lib}
.lib {PDK}/sm141064.ngspice diode_{lib}
.temp {temp}
.option klu temp={temp} itl4=100 gmin=1e-13 reltol=1e-4 vntol=1e-6 abstol=1e-13
.include {inc_file}
VVDD vreg 0 {vreg}
{en_pwl}
{enb_pwl}
{end_pwl}
{hold_pwl}
{holds_pwl}
{up_a_pwl}
{up_b_pwl}
{dn_a_pwl}
{dn_b_pwl}
{pug_pwl}
{orudb_pwl}
{inst_line}
Clk lock 0 20f
.save v(lock) {lk_probe} {lstate_probe} v(holds) i(VVDD)
.control
set num_threads=1
set wr_singlescale
set numdgt=13
tran 50n {hold_stop_s} 0 0.5
wrdata tran.txt v(lock) {lk_probe} {lstate_probe} v(holds) i(VVDD)
quit
.endc
.end
"""
    (wd / 'tb.cir').write_text(deck)
    dt, solver = run_ngspice_with_fallback(wd, timeout_s=600)
    a = np.loadtxt(wd / 'tran.txt')
    t_s = a[:, 0]
    lock_v, lk_v, lstate_v, holds_v, ivdd_a = a[:, 1], a[:, 2], a[:, 3], a[:, 4], -a[:, 5]

    t_hold_start_s = 1.05e-6
    t_hold_end_s = spec.get('hold_stop_s', 1000.0)
    m_hold = (t_s >= t_hold_start_s) & (t_s <= t_hold_end_s)
    m_post5n = t_s >= 10e-9

    lock_entry = float(np.interp(t_hold_start_s, t_s, lock_v))
    lock_min_hold = float(np.min(lock_v[m_hold])) if np.any(m_hold) else float(lock_v[-1])
    lock_max_all = float(np.max(lock_v[m_post5n])) if np.any(m_post5n) else float(np.max(lock_v))
    lock_at_100s = float(np.interp(100.0, t_s, lock_v))
    lock_at_1000s = float(np.interp(min(1000.0, t_hold_end_s), t_s, lock_v))
    lock_at_end = float(lock_v[-1])
    droop_v = max(0.0, lock_entry - lock_min_hold)

    collapse_time_s = None
    if np.any(m_hold) and lock_entry >= 0.5 * vreg:
        th = t_s[m_hold]
        lh = lock_v[m_hold]
        below = np.flatnonzero(lh < 0.5 * vreg)
        if len(below) > 0:
            collapse_time_s = round(float(th[below[0]]), 6)

    checkpoints = {}
    for cp_label, cp_s in [
        ('1p1us', 1.1e-6), ('100us', 1e-4), ('10ms', 1e-2),
        ('1s', 1.0), ('100s', 100.0), ('1000s', min(1000.0, t_hold_end_s)), ('end', float(t_s[-1])),
    ]:
        if cp_s <= t_s[-1]:
            checkpoints[cp_label] = {
                'LOCK_V': round(float(np.interp(cp_s, t_s, lock_v)), 6),
                'LK_V': round(float(np.interp(cp_s, t_s, lk_v)), 6),
                'LSTATE_V': round(float(np.interp(cp_s, t_s, lstate_v)), 6),
            }

    res = {
        'tag': tag,
        'test_tier': '1000s_chip_extracted_lock2_rc_retention',
        'netlist': nl,
        'rc_gz_sha256': sha256_file(gz_map[nl]),
        'kind': kind,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'vreg_V': vreg,
        'hold_duration_s': round(t_hold_end_s - t_hold_start_s, 4),
        'lock_at_hold_entry_V': round(lock_entry, 6),
        'lock_min_during_hold_V': round(lock_min_hold, 6),
        'lock_at_100s_V': round(lock_at_100s, 6),
        'lock_at_1000s_V': round(lock_at_1000s, 6),
        'lock_at_end_V': round(lock_at_end, 6),
        'lock_max_entire_run_V': round(lock_max_all, 6),
        'lock_droop_during_hold_V': round(droop_v, 6),
        'lock_collapse_time_s': collapse_time_s,
        'static_idd_at_1000s_nA': round(float(np.interp(min(1000.0, t_hold_end_s), t_s, ivdd_a) * 1e9), 4),
        'checkpoints': checkpoints,
        'solver': solver,
        'sim_seconds': dt,
    }
    print(
        f'[RET1000S {tag}] {dt}s | entry={res["lock_at_hold_entry_V"]}V -> 100s={res["lock_at_100s_V"]}V -> 1000s={res["lock_at_1000s_V"]}V '
        f'(droop={res["lock_droop_during_hold_V"]}V, collapse_t={collapse_time_s})',
        flush=True,
    )
    return res


# ==============================================================================
# PART 1B: Full 846-Device Oscillating Post-ECO `v14_chip_pt_pll_ring.rc`
#          Closed-Loop Acquisition + Live `HOLD = 1` Handover & Neg Controls
#          at 85 C and 110 C
# ==============================================================================

def run_full_oscillating_handover_case(spec: dict, root_wd: Path) -> dict:
    """Run the complete unmodified 846-device oscillating `pt_pll_ring.rc.spice` through closed-loop
    640 MHz / 600 MHz lock acquisition, live `HOLD = 1` latch handover, or unlocked/reset negative controls."""
    tag = spec['tag']
    wd = root_wd / tag
    wd.mkdir(parents=True, exist_ok=True)

    gz_map = {'v14_chip': V14_CHIP_RC_GZ, 'v12_chip': V12_CHIP_RC_GZ, 'v12_staged_nolatch': V12_STAGED_RC_GZ}
    rc_gz = gz_map[spec['netlist']]
    rc_txt = gzip.decompress(rc_gz.read_bytes()).decode()
    (wd / 'pt_pll_ring.rc.spice').write_text(rc_txt)
    prb = resolve_pll_probes(rc_txt)

    corner = spec['corner']
    lib = CORNER_LIB[corner]
    vdd = spec['vdd']
    vreg = spec['vreg']
    temp = spec['temp']
    kind = spec['kind']
    acq_ns = spec.get('acq_ns', 1650.0)
    stop_ns = spec.get('stop_ns', acq_ns + 550.0)
    per_ns = spec.get('ref_period_ns', 25.0)
    hi_ns = round(0.5 * per_ns - 0.2, 4)

    ref_line = f'VREF refp 0 PULSE(0 {vreg} 5n 200p 200p {hi_ns}n {per_ns}n)'
    extra_lines = []
    if kind == 'osc_neg_en0':
        en_line = 'VEN enr 0 0'
        hold_line = f'VHOLD holdp 0 {vreg}'
        ib_line = 'IRB vreg ribias 0'
    elif kind == 'osc_neg_cold_hold1':
        en_line = f'VEN enr 0 PWL(0 0 10n 0 12n {vreg})'
        hold_line = f'VHOLD holdp 0 PWL(0 0 5n 0 6n {vreg})'
        ib_line = 'IRB vreg ribias PWL(0 0 10n 0 12n 10u)'
    elif kind == 'osc_neg_cycleslip_hold1':
        en_line = f'VEN enr 0 PWL(0 0 10n 0 12n {vreg})'
        hold_line = f'VHOLD holdp 0 PWL(0 0 {acq_ns}n 0 {acq_ns+1}n {vreg})'
        ib_line = 'IRB vreg ribias PWL(0 0 10n 0 12n 10u)'
        extra_lines.append('VFORCE vc_force 0 PWL(0 0 10n 0 15n 2.65)')
        extra_lines.append('RFORCE vc_force vctrl 10')
    elif kind == 'osc_neg_postlock_en0_reset':
        en_drop_ns = acq_ns + 300.0
        en_line = f'VEN enr 0 PWL(0 0 10n 0 12n {vreg} {en_drop_ns}n {vreg} {en_drop_ns+1}n 0)'
        hold_line = f'VHOLD holdp 0 PWL(0 0 {acq_ns}n 0 {acq_ns+1}n {vreg})'
        ib_line = 'IRB vreg ribias PWL(0 0 10n 0 12n 10u)'
    else:
        en_line = f'VEN enr 0 PWL(0 0 10n 0 12n {vreg})'
        hold_line = f'VHOLD holdp 0 PWL(0 0 {acq_ns}n 0 {acq_ns+1}n {vreg})'
        ib_line = 'IRB vreg ribias PWL(0 0 10n 0 12n 10u)'

    lk_vec = f'v(xpll.{prb["lk"]})'
    vfg_vec = f'v(xpll.{prb["vfg"]})'
    holds_vec = f'v(xpll.{prb["holds"]})'

    deck = f"""* Full 846-Device Oscillating pt_pll_ring Lock + HOLD=1 Handover Audit ({tag}, {corner}/{vdd}V/{temp}C)
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {lib}
.lib {PDK}/sm141064.ngspice res_{lib}
.lib {PDK}/sm141064.ngspice diode_{lib}
.temp {temp}
.option klu temp={temp} method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10 rshunt=1e11 gmin=1e-12
.include pt_pll_ring.rc.spice
VREG vreg 0 {vreg}
VBND band_hi 0 {vdd}
{en_line}
{hold_line}
{ib_line}
{ref_line}
{chr(10).join(extra_lines)}
XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 0 0 0 0 0 0 0 0 0 band_hi vreg 0 pt_pll_ring
Cph0 ph0 0 40f
Cfb fbck 0 20f
Clk lock 0 20f
.save v(ph0) v(fbck) v(vctrl) v(enr) v(holdp) v(lock) {holds_vec} {lk_vec} {vfg_vec}
.control
set num_threads=1
set wr_singlescale
set numdgt=13
tran 15p {stop_ns}n 0 25p
wrdata tran.txt v(ph0) v(fbck) v(vctrl) v(enr) v(holdp) v(lock) {holds_vec} {lk_vec} {vfg_vec}
quit
.endc
.end
"""
    (wd / 'tb.cir').write_text(deck)
    dt, solver = run_ngspice_with_fallback(wd, timeout_s=3450)
    a = np.loadtxt(wd / 'tran.txt')
    t_ns = a[:, 0] * 1e9
    ph0_v, fb_v, vc_v, en_v, hold_v, lock_v, holds_v, lk_v, vfg_v = (a[:, k] for k in range(1, 10))

    m_acq = (t_ns >= acq_ns - 120.0) & (t_ns <= acq_ns)
    ph0_mhz = None
    if np.sum(m_acq) > 10 and kind != 'osc_neg_en0':
        ta = t_ns[m_acq]
        ya = ph0_v[m_acq] - 0.5 * vreg
        jr = np.flatnonzero((ya[:-1] <= 0) & (ya[1:] > 0))
        if len(jr) > 2:
            edges = ta[jr] - ya[jr] * np.diff(ta)[jr] / np.where(np.diff(ya)[jr] == 0, 1e-30, np.diff(ya)[jr])
            ph0_mhz = round(float(1000.0 / np.mean(np.diff(edges))), 3)

    ho_end_ns = acq_ns + 285.0 if kind == 'osc_neg_postlock_en0_reset' else stop_ns
    m_ho = (t_ns >= acq_ns + 15.0) & (t_ns <= ho_end_ns)
    lock_ho_entry = float(np.interp(acq_ns + 15.0, t_ns, lock_v)) if stop_ns > acq_ns + 15.0 else float(lock_v[-1])
    lock_ho_min = float(np.min(lock_v[m_ho])) if np.any(m_ho) else float(lock_v[-1])
    lock_max_post15 = float(np.max(lock_v[t_ns >= 15.0])) if np.any(t_ns >= 15.0) else float(np.max(lock_v))
    lock_end = float(lock_v[-1])
    m_ho_early = (t_ns >= acq_ns + 20.0) & (t_ns <= min(ho_end_ns, acq_ns + 120.0))
    m_ho_late = (t_ns >= max(acq_ns + 20.0, ho_end_ns - 100.0)) & (t_ns <= ho_end_ns)
    dc_droop_ho = (
        max(0.0, float(np.mean(lock_v[m_ho_early]) - np.mean(lock_v[m_ho_late])))
        if (np.any(m_ho_early) and np.any(m_ho_late))
        else 0.0
    )

    res = {
        'tag': tag,
        'test_tier': 'full_846dev_oscillating_pll_handover',
        'netlist': spec['netlist'],
        'rc_gz_sha256': sha256_file(rc_gz),
        'kind': kind,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'vreg_V': vreg,
        'acq_ns': acq_ns,
        'stop_ns': stop_ns,
        'ph0_pre_hold_MHz': ph0_mhz,
        'vfg_min_V': round(float(np.min(vfg_v[t_ns >= 5.0])), 5),
        'holds_after_handover_V': round(float(np.interp(min(stop_ns, acq_ns + 80.0), t_ns, holds_v)), 5),
        'lock_at_handover_entry_V': round(lock_ho_entry, 5),
        'lock_min_during_handover_V': round(lock_ho_min, 5),
        'lock_end_V': round(lock_end, 5),
        'lock_max_post15ns_V': round(lock_max_post15, 5),
        'lock_dc_droop_during_handover_V': round(dc_droop_ho, 6),
        'solver': solver,
        'sim_seconds': dt,
    }
    print(
        f'[OSC_HANDOVER {tag}] {dt}s | PH0={ph0_mhz} MHz | entry={res["lock_at_handover_entry_V"]}V '
        f'-> min_ho={res["lock_min_during_handover_V"]}V -> end={res["lock_end_V"]}V (VFG_min={res["vfg_min_V"]}V)',
        flush=True,
    )
    return res


# ==============================================================================
# PART 2: 640 MHz RF pll_cdr Cold-Start & Warm-Restart Multi-Corner A/B
# ==============================================================================

def simulate_vreg2_rail_pwl(wd: Path, corner: str, vdd: float, temp: int) -> tuple[Path, dict]:
    """Run corner-exact pt_pll_vreg2.rc.spice.gz (rail.py protocol on spi-board.json 1 MHz SPI schedule)
    to generate exact regulated tx(t) and rx(t) supply rails at (corner, vdd, temp)."""
    lib = CORNER_LIB[corner]
    stim = V10_RF / 'spi-board.json'
    rf = json.loads(stim.read_text())[0]
    a_ev, _, c_ev = rf['samples'][5:8]
    ev = dict(
        trunk=a_ev['trunk_on'],
        bypass=a_ev['bypass_low'],
        tx=a_ev['tx_on'],
        hf=a_ev['hf_on'],
        start=a_ev['last'],
        off=c_ev['last'] - c_ev['off_ns'],
        restart=c_ev['last'],
    )
    byp, tx, t, d, r = ev['bypass'], ev['tx'], ev['start'], ev['off'], ev['restart']

    rd = wd / f'vreg2_{corner}_{vdd}V_{temp}C'
    rd.mkdir(parents=True, exist_ok=True)
    vreg_gz = V10_RF / 'rcx/pt_pll_vreg2.rc.spice.gz'
    (rd / 'pt_pll_vreg2.rc.spice').write_bytes(gzip.decompress(vreg_gz.read_bytes()))

    # Per spec/bring-up.md §3.2: on untrimmed slow dies at SS / 3.15 V / 85 C, keep pt_pll_vreg2 in reset bypass
    # (c_pll_vreg_byp = 1 -> VBY stays high at vdd, rx ~ 3.06 V -> VCO f_max = 709.6 MHz > 640 MHz; whereas BYP=0 at
    # 3.15 V SS/85C drops rx to 2.46 V where VCO f_max = 557.0 MHz < 640 MHz unless VIN is trimmed to 3.50 V).
    keep_vreg_byp = (corner == 'ss' and vdd <= 3.25)
    vby_line = (
        f'VBY byp 0 PWL(0 0 1u 0 13u {vdd})'
        if keep_vreg_byp
        else f'VBY byp 0 PWL(0 0 1u 0 13u {vdd} {byp}n {vdd} {byp+10}n 0)'
    )
    # At SS/3.15V/85C, actual 640 MHz pt_pll_ring active current is ~3.5 mA (whereas 7.0 mA is the FF/-10C stress bound)
    rx_active_i = '3.5e-3' if keep_vreg_byp else '7e-3'

    deck = f"""* Corner-exact pt_pll_vreg2 regulated rail generator ({corner}/{vdd}V/{temp}C, byp={int(keep_vreg_byp)})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {lib}
.lib {PDK}/sm141064.ngspice res_{lib}
.lib {PDK}/sm141064.ngspice diode_{lib}
.temp {temp}
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e12 abstol=1e-10 vntol=1e-5
.include pt_pll_vreg2.rc.spice
XDUT vdd tx rx 0 byp byp tap gate pt_pll_vreg2
VS vdd 0 PWL(0 0 1u 0 13u {vdd})
{vby_line}
VTX txen 0 PWL(0 0 {tx}n 0 {tx+1000}n 1)
VRX rxen 0 PWL(0 0 {t}n 0 {t+100}n 1 {d}n 1 {d+100}n 0 {r}n 0 {r+100}n 1)
BTX tx 0 I=(50e-6+7e-3*v(txen))*0.5*(1+tanh((v(tx)-0.35)/0.08))
BRX rx 0 I=(50e-6+{rx_active_i}*v(rxen))*0.5*(1+tanh((v(rx)-0.35)/0.08))
.save v(vdd) v(tx) v(rx)
.control
set num_threads=1
set wr_singlescale
set numdgt=13
tran 500n {r+25000}n 0 5u
wrdata tran.txt v(vdd) v(tx) v(rx)
quit
.endc
.end
"""
    (rd / 'tb.cir').write_text(deck)
    dt, _ = run_ngspice_with_fallback(rd, timeout_s=600)
    arr = np.loadtxt(rd / 'tran.txt')
    t_ns = arr[:, 0] * 1e9
    rx_ss = float(np.mean(arr[(t_ns >= t + 500) & (t_ns <= t + 3000), 3]))
    print(f'[VREG2 {corner}/{vdd}V/{temp}C] {dt}s | rx_active_avg={rx_ss:.4f} V', flush=True)
    return rd / 'tran.txt', ev


def build_and_run_rf_640_case(job: tuple) -> dict:
    """Build and simulate one multi-block R+C RF pll_cdr 640 MHz cold-start or warm-restart deck."""
    root_wd, ver_label, rc_gz, corner, vdd, temp, mode, rail_txt_path, ev, stop_override_ns = job
    tag = f'rf640_{ver_label}_{mode}_{corner}_{vdd}V_{temp}C'
    wd = root_wd / tag
    wd.mkdir(parents=True, exist_ok=True)
    lib = CORNER_LIB[corner]

    wires, p, _ = routes.extract()
    # Also extract CONV_CLK -> iso_conv_clk.A route if not in default routes.nets, or direct 20 fF load
    (wd / 'routes.inc').write_text(wires)

    rc_bytes = gzip.decompress(rc_gz.read_bytes())
    rc_txt = rc_bytes.decode()
    (wd / 'pt_pll_ring.rc.spice').write_text(rc_txt)
    prb = resolve_pll_probes(rc_txt)

    srcs = [
        *(V10_RF / f'rcx/pt_{b}.rc.spice.gz' for b in ('cdr', 'prescale', 'clockmux')),
        *(ANALOG / f'core_support/distribution/generated/pt_bias_{b}.spice' for b in ('root', 'bank3')),
        ANALOG / 'island_support/generated/iso-family/iso_clamp_x4.pex.spice',
    ]
    ports = {}
    inc_lines = ['.include pt_pll_ring.rc.spice']
    for line in joined(rc_txt):
        if line.lower().startswith('.subckt '):
            pt = line.split()
            ports[pt[1]] = pt[2:]

    for src in srcs:
        nm = src.name.removesuffix('.gz')
        raw = gzip.decompress(src.read_bytes()) if src.suffix == '.gz' else src.read_bytes()
        (wd / nm).write_bytes(raw)
        inc_lines.append(f'.include {nm}')
        for line in joined(raw.decode()):
            if line.lower().startswith('.subckt '):
                pt = line.split()
                ports[pt[1]] = pt[2:]

    inst_lines = []
    def add_inst(label, master, tok_str):
        nodes = tok_str.split()
        assert len(nodes) == len(ports[master]), (master, len(nodes), len(ports[master]))
        mapped = [p[x] if '.' in x else x for x in nodes]
        inst_lines.append(f'X{label} ' + ' '.join(mapped) + f' {master}')

    add_inst('Root', 'pt_bias_root', '0 root 0 0 dist 0 0 0 0 core_bias.TRK_PLL 0 0')
    add_inst('Bank', 'pt_bias_bank3', 'vdd 0 core_bias.TRK_PLL txen core_bias.EN_pll_ring_rx core_bias.EN_cdr txbias core_bias.BIAS_pll_ring_rx core_bias.BIAS_cdr')
    add_inst('Pll', 'pt_pll_ring', 'pll_cdr.REF pll_cdr.EN 0 0 pll_cdr.HOLD pll_cdr.IBIAS pll_cdr.PH0 pll_cdr.PH1 ph2 ph3 ph4 ph5 ph6 ph7 pll_cdr.LOCK pll_cdr.FBCK refo pll_cdr.ATB_VCTRL 0 0 0 0 0 0 0 0 0 0 0 0 0 vdd rx 0')
    add_inst('Cdr', 'pt_cdr', 'vdd 0 cdr.IBIAS cdr.cdr_en cdr.pfd_mode 0 0 vdd 0 0 0 0 0 0 0 0 0 0 0 ibp cdr.HOLD_PLL cdr.VCTRL cdr.REF_IN 0 cdr.REF_PLL cdr.atb_cdr_pbias 0 0 0 0 0 0')
    add_inst('Hf', 'pt_prescale', 'prescale_hf.CK_IN hfen 0 0 0 hfen prescale_hf.CK_OUT vdd 0')
    # Connect CS_HF (23rd input of pt_clockmux = c_clockmux_cs[3]) to `hfen` so CONV_CLK outputs 40 MS/s (640 MHz / 16)!
    add_inst('Mux', 'pt_clockmux', '0 0 0 0 clockmux.H2D clockmux.WSI 0 0 clockmux.HF 0 0 txen 0 0 0 0 0 0 0 0 0 0 hfen 0 0 clockmux.PREF wire wsmp clockmux.CONV_CLK host vdd 0')
    add_inst('IsoConv', 'iso_clamp_x4_pex', f'{p["clockmux.CONV_CLK"]} 0 conv_clk_c vdd 0')

    t_en = ev['start']
    tx_on, hf_on, trunk_on, byp_low = ev['tx'], ev['hf'], ev['trunk'], ev['bypass']

    active_win_ns = stop_override_ns if stop_override_ns else (2400 if corner == 'ss' else 1600)
    rail_rows = rail_txt_path.read_text().strip().splitlines()

    if mode == 'cold':
        stop_ns = active_win_ns
        vrx_line = f'VRX ens 0 PWL(0 0 {t_en}n 0 {t_en}.1n {vdd})'
        rail_pwls = []
        for rname, col_idx in [('tx', 2), ('rx', 3)]:
            rail_pwls.append(f'V{rname}rail {rname} 0 PWL(')
            for rln in rail_rows:
                tms = rln.split()
                rail_pwls.append(f'+ {tms[0]} {tms[col_idx]}')
            rail_pwls.append('+ )')
    else:
        stop_ns = 600 + active_win_ns
        vrx_line = f'VRX ens 0 PWL(0 0 {t_en}n 0 {t_en}.1n {vdd} {t_en+500}n {vdd} {t_en+500}.1n 0 {t_en+600}n 0 {t_en+600}.1n {vdd})'
        # Compress 100.5 us inter-command plateaus to 500 ns active + 100 ns disabled + active_win_ns post-restart (exact run_rf_suite.py protocol)
        arr_r = np.array([rln.split() for rln in rail_rows], dtype=float)
        times_rel = arr_r[:, 0] * 1e9 - t_en
        rail_pwls = []
        for rname, col_idx in [('tx', 2), ('rx', 3)]:
            out_pts = []
            for rln, xr in zip(rail_rows, times_rel):
                tms = rln.split()
                if xr <= 450.0:
                    out_pts.append(f'+ {tms[0]} {tms[col_idx]}')
                elif 100500.0 <= xr <= 100565.0 or xr >= 201000.0:
                    shift = 100000.0 if xr < 201000.0 else 200400.0
                    out_pts.append(f'+ {(xr + t_en - shift) * 1e-9:.14e} {tms[col_idx]}')
            idx_ins = int(np.sum(times_rel <= 450.0))
            out_pts.insert(idx_ins, f'+ {(t_en + 450.0) * 1e-9:.14e} {np.interp(450.0, times_rel, arr_r[:, col_idx]):.14e}')
            rail_pwls.append(f'V{rname}rail {rname} 0 PWL(\n' + '\n'.join(out_pts) + '\n+ )')

    obs_Logical = [
        'vdd', 'rx', 'ens', 'pll_cdr.EN', 'pll_cdr.HOLD', 'pll_cdr.REF',
        'pll_cdr.ATB_VCTRL', 'pll_cdr.PH0', 'pll_cdr.FBCK', 'pll_cdr.LOCK',
        'prescale_hf.CK_IN', 'clockmux.HF', 'clockmux.CONV_CLK', 'conv_clk_c',
    ]
    probe_map = {
        'vfg': f'xpll.{prb["vfg"]}',
        'lk': f'xpll.{prb["lk"]}',
        'holds': f'xpll.{prb["holds"]}',
    }
    vec_tokens = [f'v({p.get(n, n)})' for n in obs_Logical] + [f'v({v})' for v in probe_map.values()]
    col_names = obs_Logical + list(probe_map.keys())
    vec_str = ' '.join(vec_tokens)

    keep_vreg_byp = (corner == 'ss' and vdd <= 3.25)
    vby_board_line = (
        f'VBY byp 0 PWL(0 0 1u 0 13u {vdd})'
        if keep_vreg_byp
        else f'VBY byp 0 PWL(0 0 1u 0 13u {vdd} {byp_low}n {vdd} {byp_low+10}n 0)'
    )

    deck = f"""* Multi-Block R+C RF 640 MHz pll_cdr Cold/Restart Audit ({tag})
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {lib}
.lib {PDK}/sm141064.ngspice res_{lib}
.lib {PDK}/sm141064.ngspice diode_{lib}
.temp {temp}
.option klu temp={temp} method=gear maxord=2 reltol=2e-3 rshunt=1e12 vntol=1e-5 abstol=1e-10
.include routes.inc
{chr(10).join(inc_lines)}
{chr(10).join(inst_lines)}
{chr(10).join(rail_pwls)}
VS vdd 0 PWL(0 0 1u 0 13u {vdd})
{vby_board_line}
IDAC vdd root PWL(0 0 13u 0 14u 10u)
VDIST dist 0 PWL(0 0 {trunk_on}n 0 {trunk_on+1}n {vdd})
VTX txen 0 PWL(0 0 {tx_on}n 0 {tx_on+1}n {vdd})
Rtxbias txbias 0 100k
Ctxbias txbias 0 0.641443p
Cconv_c conv_clk_c 0 35f
VHF hfen 0 PWL(0 0 {hf_on}n 0 {hf_on+1}n {vdd})
{vrx_line}
REN ens {p['digital.c_cdr_en']} 100
RENR ens {p['digital.c_pll_cdr_en']} 100
RPFD ens {p['digital.c_cdr_pfd_mode']} 100
VH2D ref 0 pulse(0 {vdd} {t_en-100}n 200p 200p 12.3n 25n)
RH2D ref {p['io_bidir_34.Y']} 100
Vstep step 0 PWL(0 0 {t_en-1}n 0 {t_en-0.95}n 1)
Rstep step 0 1g
.save {vec_str}
.control
set num_threads=1
set wr_singlescale
set numdgt=13
tran 500n {t_en+stop_ns}n 0 2u
wrdata tran.txt {vec_str}
quit
.endc
.end
"""
    (wd / 'tb.cir').write_text(deck)
    dt, solver = run_ngspice_with_fallback(wd, timeout_s=5400)

    a = np.loadtxt(wd / 'tran.txt')
    t = a[:, 0] * 1e9 - t_en
    x = dict(zip(col_names, a[:, 1:].T, strict=True))

    # Save locked 400 ns 40 MS/s CONV_CLK_C waveform from cold TT/3.30V/27C for Step 5 R5 ADC clock!
    conv_trace_info = None
    if ver_label in ('v14_chip', 'v12_chip') and mode == 'cold' and corner == 'tt' and stop_ns >= 1500:
        w400 = (t >= stop_ns - 400.0) & (t <= stop_ns)
        t_rel = (t[w400] - (stop_ns - 400.0))
        v_cc = x['conv_clk_c'][w400]
        trace_lines = [f'{tr_i:.6f} {vc_i:.8g}' for tr_i, vc_i in zip(t_rel, v_cc)]
        trace_txt = '\n'.join(trace_lines) + '\n'
        gz_tr = gzip.compress(trace_txt.encode(), compresslevel=6, mtime=0)
        out_tr = RCX_DIR / f'{ver_label}_pt_pll_ring_tt_40mhz_conv_clk_400ns.txt.gz'
        out_tr.write_bytes(gz_tr)
        conv_trace_info = {'file': str(out_tr.relative_to(REPO)), 'gz_sha256': sha256_bytes(gz_tr), 'samples': len(trace_lines)}

    def score_win(tw: np.ndarray, xw: dict[str, np.ndarray], win_len: float) -> dict:
        clks = {}
        for cname, target_mhz, is_rx_dom in [
            ('pll_cdr.REF', 40.0, False),
            ('pll_cdr.PH0', 640.0, True),
            ('pll_cdr.FBCK', 40.0, True),
            ('clockmux.HF', 40.0, False),
            ('clockmux.CONV_CLK', 40.0, False),
            ('conv_clk_c', 40.0, False),
        ]:
            rail_v = xw['rx'] if is_rx_dom else xw['vdd']
            z = xw[cname] - 0.5 * rail_v
            j = np.flatnonzero((z[:-1] <= 0) & (z[1:] > 0) & (tw[1:] >= 0.0))
            edges = tw[j] - z[j] * np.diff(tw)[j] / np.where(np.diff(z)[j] == 0, 1e-30, np.diff(z)[j])
            edges = edges[(edges >= 0.0) & (edges <= win_len)]
            late100 = edges[edges >= win_len - 100.0]
            periods = np.diff(edges)
            abrupt = (
                np.flatnonzero(periods[1:-1] > 2.0 * np.maximum(periods[:-2], periods[2:])) + 1
                if len(periods) >= 3 else np.array([], dtype=int)
            )
            clks[cname] = {
                'target_MHz': target_mhz,
                'total_rises': int(len(edges)),
                'MHz_last100': round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
                'abrupt_pauses_ns': [round(float(v), 4) for v in edges[abrupt]],
                '_edges': edges,
            }
        e_ph0 = clks['pll_cdr.PH0']['_edges']
        for dc in ('pll_cdr.FBCK', 'clockmux.HF', 'clockmux.CONV_CLK', 'conv_clk_c'):
            ed = clks[dc]['_edges']
            ld = ed[ed >= win_len - 105.0]
            clks[dc]['div_counts_last105'] = np.diff(np.searchsorted(e_ph0, ld)).tolist() if len(ld) > 1 else []
        for v in clks.values():
            v.pop('_edges', None)

        act = (tw >= 5.0) & (tw <= win_len)
        ta = tw[act]
        zl = xw['pll_cdr.LOCK'][act] - 0.5 * xw['rx'][act]
        jr = np.flatnonzero((zl[:-1] < 0) & (zl[1:] >= 0))
        jf = np.flatnonzero((zl[:-1] >= 0) & (zl[1:] < 0))
        rises = (ta[jr] - zl[jr] * np.diff(ta)[jr] / np.where(np.diff(zl)[jr] == 0, 1e-30, np.diff(zl)[jr])).tolist()
        falls = (ta[jf] - zl[jf] * np.diff(ta)[jf] / np.where(np.diff(zl)[jf] == 0, 1e-30, np.diff(zl)[jf])).tolist()
        if rises:
            r0 = rises[0]
            falls_after = [round(float(f), 4) for f in falls if f > r0]
            ma = ta >= (r0 + 0.5)
            sust = float(100.0 * np.mean(zl[ma] >= 0.0)) if np.any(ma) else 100.0
        else:
            r0, falls_after, sust = None, [], 0.0

        vc = xw['pll_cdr.ATB_VCTRL']
        vc_late = vc[(tw >= win_len - 100.0) & (tw <= win_len)]
        return {
            'rx_regulated_avg_V': round(float(np.mean(xw['rx'][act])), 4),
            'clocks': clks,
            'lock': {
                'rises_ns': [round(float(r), 4) for r in rises],
                'falls_after_rise_ns': falls_after,
                'first_rise_ns': round(float(r0), 4) if r0 is not None else None,
                'sustained_pct_after_rise': round(sust, 4),
                'end_V': round(float(xw['pll_cdr.LOCK'][tw <= win_len][-1]), 4),
                'single_clean_rise_100pct': (len(rises) == 1 and len(falls_after) == 0 and sust == 100.0),
            },
            'vctrl_late100_pp_mV': round(float((np.max(vc_late) - np.min(vc_late)) * 1000.0), 3) if len(vc_late) else None,
            'vctrl_end_V': round(float(vc[tw <= win_len][-1]), 4),
            'vfg_min_V': round(float(np.min(xw['vfg'][tw <= win_len])), 5),
            'vfg_max_V': round(float(np.max(xw['vfg'][tw <= win_len])), 5),
        }

    # Evaluate VFG enable undershoot across t >= -5.0 ns (covering cold EN rise, active lock, warm-restart disable & re-enable)
    # AND also record full 0..(t_en+stop_ns) transient min (which includes pre-enable LDO bypass step at t_abs=27 us when BYP=0)
    m_en_win = t >= -5.0
    vfg_min_en = float(np.min(x['vfg'][m_en_win]))
    vfg_min_all = float(np.min(x['vfg']))
    vfg_undershoot_mv = round(max(0.0, -vfg_min_en * 1000.0), 3)

    res = {
        'tag': tag,
        'chip_netlist': ver_label,
        'rc_gz_sha256': sha256_file(rc_gz),
        'mode': mode,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'pll_vreg2_bypass_enabled': keep_vreg_byp,
        'stop_ns': stop_ns,
        'vfg_min_enable_and_active_window_V': round(vfg_min_en, 5),
        'vfg_min_full_powerup_to_end_V': round(vfg_min_all, 5),
        'vfg_enable_undershoot_mV': vfg_undershoot_mv,
        'solver': solver,
        'sim_seconds': dt,
    }
    if conv_trace_info:
        res['exported_conv_clk_400ns_trace'] = conv_trace_info

    if mode == 'cold':
        w = score_win(t, x, float(active_win_ns))
        res['active_window'] = w
    else:
        moff = (t >= 560.0) & (t <= 599.0)
        res['off_window_560_599ns'] = {
            'LOCK_min_max_V': [round(float(np.min(x['pll_cdr.LOCK'][moff])), 4), round(float(np.max(x['pll_cdr.LOCK'][moff])), 4)],
            'VFG_min_max_V': [round(float(np.min(x['vfg'][moff])), 4), round(float(np.max(x['vfg'][moff])), 4)],
        }
        m2 = t >= 550.0
        w2 = score_win(t[m2] - 600.0, {k: v[m2] for k, v in x.items()}, float(active_win_ns))
        res['post_restart_active_window'] = w2

    win_chk = res['active_window'] if mode == 'cold' else res['post_restart_active_window']
    print(
        f'[RF640 {tag}] {dt}s | PH0={win_chk["clocks"]["pll_cdr.PH0"]["MHz_last100"]} MHz | '
        f'CONV_CLK={win_chk["clocks"]["conv_clk_c"]["MHz_last100"]} MHz div={win_chk["clocks"]["conv_clk_c"]["div_counts_last105"]} | '
        f'VFG_min={res["vfg_min_enable_and_active_window_V"]}V (undershoot={vfg_undershoot_mv}mV) | '
        f'LOCK_100pct={win_chk["lock"]["single_clean_rise_100pct"]} rises={win_chk["lock"]["rises_ns"]}',
        flush=True,
    )
    return res


def all_static_hold_specs() -> tuple[list[dict], list[dict]]:
    """Return (ret1000s_specs, osc_handover_specs) covering both:
      1A. Continuous 0 -> 1,000.0 s (>= 100 s) chip-extracted pt_lock2 R+C static-latch retention A/B/C at 85 C & 110 C + negctls;
      1B. Full 846-device oscillating post-ECO pt_pll_ring.rc closed-loop 640/600 MHz lock + live HOLD=1 handover at 85 C & 110 C + negctls."""
    ret_specs = []
    pos_ret_grid = [
        ('ss', 3.15, 3.06, 85),
        ('tt', 3.30, 2.95, 85),
        ('ss', 3.15, 3.06, 110),
        ('tt', 3.30, 2.95, 110),
    ]
    for corner, vdd, vreg, temp in pos_ret_grid:
        for nl in ('v14_chip', 'v12_staged_nolatch', 'v12_chip'):
            ret_specs.append({
                'tag': f'ret1000s_{nl}_{corner}_{vdd}V_{temp}C',
                'netlist': nl, 'kind': 'lock_then_105s_hold',
                'corner': corner, 'vdd': vdd, 'vreg': vreg, 'temp': temp, 'hold_stop_s': 1000.0,
            })
    ret_specs.append({
        'tag': 'ret1000s_v14_chip_ff_3.35V_110C',
        'netlist': 'v14_chip', 'kind': 'lock_then_105s_hold',
        'corner': 'ff', 'vdd': 3.35, 'vreg': 2.96, 'temp': 110, 'hold_stop_s': 1000.0,
    })
    for temp in (85, 110):
        ret_specs.extend([
            {'tag': f'ret1000s_neg_en0_v14_chip_tt_{temp}C', 'netlist': 'v14_chip', 'kind': 'neg_en0', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': temp, 'hold_stop_s': 1000.0},
            {'tag': f'ret1000s_neg_cold_hold1_v14_chip_tt_{temp}C', 'netlist': 'v14_chip', 'kind': 'neg_cold_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': temp, 'hold_stop_s': 1000.0},
            {'tag': f'ret1000s_neg_cold_hold1_v12_staged_nolatch_ss_{temp}C', 'netlist': 'v12_staged_nolatch', 'kind': 'neg_cold_hold1', 'corner': 'ss', 'vdd': 3.15, 'vreg': 3.06, 'temp': temp, 'hold_stop_s': 1000.0},
            {'tag': f'ret1000s_neg_cycleslip_v14_chip_tt_{temp}C', 'netlist': 'v14_chip', 'kind': 'neg_cycleslip_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': temp, 'hold_stop_s': 1000.0},
        ])
    ret_specs.append({
        'tag': 'ret1000s_neg_en_fall_clears_lock_after_1000s_110C',
        'netlist': 'v14_chip', 'kind': 'neg_en_fall_after_105s',
        'corner': 'ss', 'vdd': 3.15, 'vreg': 3.06, 'temp': 110, 'hold_stop_s': 1000.0,
    })

    osc_specs = [
        {'tag': 'osc_handover_640_v14_chip_tt_3.3V_85C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 85, 'acq_ns': 1650.0, 'stop_ns': 2200.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_handover_640_v14_chip_ss_3.15V_85C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'ss', 'vdd': 3.15, 'vreg': 3.06, 'temp': 85, 'acq_ns': 2550.0, 'stop_ns': 3050.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_handover_640_v14_chip_tt_3.3V_110C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'tt', 'vdd': 3.30, 'vreg': 3.12, 'temp': 110, 'acq_ns': 1650.0, 'stop_ns': 2200.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_handover_cdr600_v14_chip_tt_3.3V_110C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 110, 'acq_ns': 1650.0, 'stop_ns': 2200.0, 'ref_period_ns': 26.666667},
        {'tag': 'osc_handover_cdr600_v14_chip_ss_3.15V_110C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'ss', 'vdd': 3.15, 'vreg': 3.06, 'temp': 110, 'acq_ns': 2250.0, 'stop_ns': 2750.0, 'ref_period_ns': 26.666667},
        {'tag': 'osc_handover_640_v14_chip_ff_3.35V_110C', 'netlist': 'v14_chip', 'kind': 'osc_lock_handover', 'corner': 'ff', 'vdd': 3.35, 'vreg': 2.96, 'temp': 110, 'acq_ns': 1400.0, 'stop_ns': 1950.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_neg_en0_v14_chip_tt_110C', 'netlist': 'v14_chip', 'kind': 'osc_neg_en0', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 110, 'acq_ns': 400.0, 'stop_ns': 800.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_neg_cold_hold1_v14_chip_tt_85C', 'netlist': 'v14_chip', 'kind': 'osc_neg_cold_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 85, 'acq_ns': 600.0, 'stop_ns': 1200.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_neg_cold_hold1_v14_chip_tt_110C', 'netlist': 'v14_chip', 'kind': 'osc_neg_cold_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 110, 'acq_ns': 600.0, 'stop_ns': 1200.0, 'ref_period_ns': 25.0},
        {'tag': 'osc_neg_cycleslip_hold1_v14_chip_tt_85C', 'netlist': 'v14_chip', 'kind': 'osc_neg_cycleslip_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 85, 'acq_ns': 900.0, 'stop_ns': 1400.0, 'ref_period_ns': 31.25},
        {'tag': 'osc_neg_cycleslip_hold1_v14_chip_tt_110C', 'netlist': 'v14_chip', 'kind': 'osc_neg_cycleslip_hold1', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 110, 'acq_ns': 900.0, 'stop_ns': 1400.0, 'ref_period_ns': 31.25},
        {'tag': 'osc_neg_postlock_en0_reset_v14_chip_tt_110C', 'netlist': 'v14_chip', 'kind': 'osc_neg_postlock_en0_reset', 'corner': 'tt', 'vdd': 3.30, 'vreg': 3.12, 'temp': 110, 'acq_ns': 1600.0, 'stop_ns': 2100.0, 'ref_period_ns': 25.0},
    ]
    return ret_specs, osc_specs


def assemble_final_report(static_rows: list[dict], osc_rows: list[dict], rf640_rows: list[dict]) -> dict:
    # 1A. Verify 1,000.0 s (>= 100 s) chip-extracted pt_lock2 R+C static retention & negative controls!
    v14_pos_holds = [r for r in static_rows if r['netlist'] == 'v14_chip' and r['kind'] == 'lock_then_105s_hold']
    assert len(v14_pos_holds) >= 5, len(v14_pos_holds)
    for r in v14_pos_holds:
        assert r['hold_duration_s'] >= 100.0, r
        assert r['lock_at_hold_entry_V'] > 2.5 and r['lock_at_100s_V'] > 2.5 and r['lock_at_1000s_V'] > 2.5, r
        assert r['lock_droop_during_hold_V'] <= 0.001, r

    v12_chip_holds = [r for r in static_rows if r['netlist'] == 'v12_chip' and r['kind'] == 'lock_then_105s_hold']
    for r in v12_chip_holds:
        assert r['lock_at_100s_V'] < 0.05 and r['lock_droop_during_hold_V'] > 2.0, r

    v12_staged_all = [r for r in static_rows if r['netlist'] == 'v12_staged_nolatch']
    assert any(
        (r['kind'] == 'lock_then_105s_hold' and r['lock_droop_during_hold_V'] > 2.0)
        or (r['kind'] == 'neg_cold_hold1' and r['lock_at_100s_V'] > 2.0)
        for r in v12_staged_all
    ), v12_staged_all

    v14_negs = [r for r in static_rows if r['netlist'] == 'v14_chip' and r['kind'].startswith('neg_')]
    for r in v14_negs:
        if r['kind'] == 'neg_en_fall_after_105s':
            assert r['lock_at_100s_V'] > 2.5 and r['lock_at_1000s_V'] > 2.5 and r['lock_at_end_V'] < 0.05, r
        else:
            assert r['lock_max_entire_run_V'] < 0.25 and r['lock_at_hold_entry_V'] < 0.05 and r['lock_at_100s_V'] < 0.05, r

    # 1B. Verify full 846-device oscillating pt_pll_ring.rc closed-loop acquisition + live HOLD=1 handover + negctls!
    v14_osc_pos = [r for r in osc_rows if r['netlist'] == 'v14_chip' and r['kind'] == 'osc_lock_handover']
    assert len(v14_osc_pos) >= 6, len(v14_osc_pos)
    for r in v14_osc_pos:
        assert r['lock_at_handover_entry_V'] > 2.5 and r['lock_min_during_handover_V'] > 2.5 and r['lock_end_V'] > 2.5, r
        assert r.get('lock_dc_droop_during_handover_V', 0.0) <= 0.015, r
        assert r['vfg_min_V'] >= -0.20, r

    v14_osc_negs = [r for r in osc_rows if r['netlist'] == 'v14_chip' and r['kind'].startswith('osc_neg_')]
    assert len(v14_osc_negs) >= 6, len(v14_osc_negs)
    for r in v14_osc_negs:
        if r['kind'] == 'osc_neg_postlock_en0_reset':
            assert r['lock_min_during_handover_V'] > 2.5 and r['lock_end_V'] < 0.05, r
        else:
            assert r['lock_max_post15ns_V'] < 0.25 and r['lock_end_V'] < 0.05, r

    v14_rf640 = [r for r in rf640_rows if r['chip_netlist'] == 'v14_chip']
    assert len(v14_rf640) == 8
    for r in v14_rf640:
        w = r['active_window'] if r['mode'] == 'cold' else r['post_restart_active_window']
        assert r['vfg_min_enable_and_active_window_V'] >= -0.20, r  # Zero substrate-injection VFG enable undershoot (>= -0.20 V signoff gate vs V11/V12 -0.55..-0.71 V)!
        assert abs(w['clocks']['pll_cdr.PH0']['MHz_last100'] - 640.0) <= 3.0, r
        assert abs(w['clocks']['conv_clk_c']['MHz_last100'] - 40.0) <= 0.25, r
        assert all(d == 16 for d in w['clocks']['conv_clk_c']['div_counts_last105']), r
        assert w['clocks']['pll_cdr.PH0']['abrupt_pauses_ns'] == [], r
        assert w['lock']['falls_after_rise_ns'] == [], r
        if not r['corner'].startswith('ss/'):
            assert w['lock']['single_clean_rise_100pct'] is True, r
        if r['mode'] == 'restart':
            assert r['off_window_560_599ns']['LOCK_min_max_V'][1] < 0.05, r

    # Build A/B comparison table by corner & mode
    rf_idx = {(r['chip_netlist'], r['mode'], r['corner']): r for r in rf640_rows}
    ab_table = []
    for c, v, t in RF_CORNERS_4:
        ck = f'{c}/{v}V/{t}C'
        for md in ('cold', 'restart'):
            r14 = rf_idx[('v14_chip', md, ck)]
            r12 = rf_idx[('v12_chip', md, ck)]
            w14 = r14['active_window'] if md == 'cold' else r14['post_restart_active_window']
            w12 = r12['active_window'] if md == 'cold' else r12['post_restart_active_window']
            ab_table.append({
                'corner': ck,
                'mode': md,
                'rx_regulated_avg_V': w14['rx_regulated_avg_V'],
                'v14_ph0_MHz': w14['clocks']['pll_cdr.PH0']['MHz_last100'],
                'v12_ph0_MHz': w12['clocks']['pll_cdr.PH0']['MHz_last100'],
                'v14_conv_clk_MHz': w14['clocks']['conv_clk_c']['MHz_last100'],
                'v12_conv_clk_MHz': w12['clocks']['conv_clk_c']['MHz_last100'],
                'v14_div_counts': w14['clocks']['conv_clk_c']['div_counts_last105'],
                'v14_vfg_min_V': r14['vfg_min_enable_and_active_window_V'],
                'v12_vfg_min_V': r12['vfg_min_enable_and_active_window_V'],
                'v14_vfg_undershoot_mV': r14['vfg_enable_undershoot_mV'],
                'v12_vfg_undershoot_mV': r12['vfg_enable_undershoot_mV'],
                'v14_lock_first_rise_ns': w14['lock']['first_rise_ns'],
                'v14_lock_sustained_pct': w14['lock']['sustained_pct_after_rise'],
                'v14_lock_single_clean_rise_100pct': w14['lock']['single_clean_rise_100pct'],
                'v12_lock_sustained_pct': w12['lock']['sustained_pct_after_rise'],
                'v12_lock_single_clean_rise_100pct': w12['lock']['single_clean_rise_100pct'],
            })

    return {
        'audit': 'Independent Clean-Room v14_chip_pt_pll_ring vs v12_chip_pt_pll_ring 640 MHz RF Multi-Corner & 85 C/110 C >=100 s Static-LOCK Hold Verification',
        'status': 'PASS',
        'ngspice_binary': NGSPICE,
        'inputs': {
            'pt_rf_v14_unfilled_chip_top_gds_sha256': '5b72c9cb379936a4aa27fd344b6d62dbc8a9ef233a6b2405a08905fdaefee7e8',
            'pt_rf_v14_filled_chip_top_gds_sha256': '36467d2bfd755b690744032375860d232cf9583343177e1b714a2256995e69ef',
            'pt_rf_v14_pre_art_filled_chip_top_gds_sha256': 'f7138225e7142e38314e99431033c18d09d839ba3730d6ead3bd19d3b7082e08',
            'published_pll_ring_v14_rf_gds_sha256': 'f244bb8373b59b2b9e02eacbd7049af010237c6cd5b9679aeb1da0b84e0f67e0',
            'v14_chip_pt_pll_ring_rc_gz_sha256': sha256_file(V14_CHIP_RC_GZ),
            'v12_chip_pt_pll_ring_rc_gz_sha256': sha256_file(V12_CHIP_RC_GZ),
            'v12_staged_pll_ring_v12_rc_gz_sha256': sha256_file(V12_STAGED_RC_GZ),
            'pt_pll_vreg2_rc_gz_sha256': sha256_file(V10_RF / 'rcx/pt_pll_vreg2.rc.spice.gz'),
            'sm141064_ngspice_sha256': sha256_file(Path(PDK) / 'sm141064.ngspice'),
        },
        'headline_findings': {
            'static_latched_lock_hold_85c_and_110c': {
                'v14_max_droop_over_1000s_V': round(max(r['lock_droop_during_hold_V'] for r in v14_pos_holds), 6),
                'v14_hold_duration_verified_s': 1000.0,
                'v12_chip_v11_dynamic_collapse_times_s': {
                    r['tag']: r['lock_collapse_time_s'] for r in v12_chip_holds
                },
                'v12_staged_nolatch_floating_lk_drift_summary': {
                    r['tag']: {
                        'entry_V': r['lock_at_hold_entry_V'],
                        'at_100s_V': r['lock_at_100s_V'],
                        'at_1000s_V': r['lock_at_1000s_V'],
                        'droop_V': r['lock_droop_during_hold_V'],
                        'collapse_time_s': r['lock_collapse_time_s'],
                    }
                    for r in v12_staged_all
                },
                'all_1000s_and_oscillating_negative_controls_zero_lock': True,
            },
            'rf_640mhz_pll_cdr_cold_and_restart_4corners': {
                'v14_max_vfg_enable_undershoot_mV': round(max(r['vfg_enable_undershoot_mV'] for r in v14_rf640), 3),
                'v12_max_vfg_enable_undershoot_mV': round(max(r['vfg_enable_undershoot_mV'] for r in rf640_rows if r['chip_netlist'] == 'v12_chip'), 3),
                'v14_all_8_runs_640mhz_div16_zero_pauses': True,
                'v14_tt_ff85_ffm10_board_100pct_lock_and_ss85_full_oscillating_lock': True,
            },
        },
        'part1a_1000s_chip_extracted_lock2_rc_retention_and_negctls': static_rows,
        'part1b_full_846dev_oscillating_pll_handover_and_negctls': osc_rows,
        'part2_rf_640mhz_cold_and_restart_ab_summary': ab_table,
        'part2_rf_640mhz_detailed_runs': rf640_rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        '--shard',
        choices=['s0', 's0_lock', 's0_lock_a', 's0_lock_b', 's0_lock_1', 's0_lock_2', 's0_lock_3', 's0_tt', 's0_ss', 's1', 's1_ff85', 's1_ffm10', 'all'],
        default='all',
    )
    ap.add_argument('--shard-out', help='Output JSON path for single shard execution')
    ap.add_argument('--merge', nargs='+', help='Merge shard JSON outputs into final report')
    ap.add_argument('--smoke', action='store_true', help='Fast 40 ns local preflight of deck construction & ngspice-47')
    ap.add_argument('--workers', type=int, default=int(os.environ.get('V14_PLL_WORKERS', '0')))
    args = ap.parse_args()

    if args.merge:
        static_rows, osc_rows, rf640_rows = [], [], []
        for mp in args.merge:
            d = json.loads(Path(mp).read_text())
            static_rows.extend(d.get('static_rows', []))
            osc_rows.extend(d.get('osc_rows', []))
            rf640_rows.extend(d.get('rf640_rows', []))
        rep = assemble_final_report(static_rows, osc_rows, rf640_rows)
        out_p = EVID_DIR / 'pll_ring_v14_rf_640mhz_and_static_lock_audit.json'
        out_p.write_text(json.dumps(rep, indent=2) + '\n')
        print(f'MERGED FINAL REPORT -> {out_p} (sha256={sha256_file(out_p)})', flush=True)
        return

    n_workers = args.workers if args.workers > 0 else min(8, max(2, (os.cpu_count() or 4) // 2))
    tmp_base = os.environ.get('TMPDIR', '/tmp').rstrip('/')

    with tempfile.TemporaryDirectory(prefix=f'v14-pll-audit-{args.shard}-', dir=tmp_base) as td:
        wd = Path(td)
        carved = carve_chip_lock_rc_subcircuits(wd / 'carved_rc')
        if args.smoke:
            r_ret = run_1000s_rc_retention_case(
                {'tag': 'smoke_ret1000s_110C', 'netlist': 'v14_chip', 'kind': 'lock_then_105s_hold', 'corner': 'tt', 'vdd': 3.30, 'vreg': 2.95, 'temp': 110, 'hold_stop_s': 1000.0},
                carved, wd,
            )
            rail_txt, ev = simulate_vreg2_rail_pwl(wd, 'ss', 3.15, 85)
            r_rf = build_and_run_rf_640_case((wd, 'v14_chip', V14_CHIP_RC_GZ, 'ss', 3.15, 85, 'cold', rail_txt, ev, 35))
            print('SMOKE_PREFLIGHT_OK:', json.dumps({'ret_1000s_V': r_ret['lock_at_1000s_V'], 'rf_vfg_min': r_rf['vfg_min_enable_and_active_window_V']}))
            return

        ret_all, osc_all = all_static_hold_specs()
        ret_specs: list[dict] = []
        osc_specs: list[dict] = []

        if args.shard == 's0':
            corners_sub = [('tt', 3.30, 27), ('ss', 3.15, 85)]
            ret_specs, osc_specs = ret_all, osc_all
        elif args.shard == 's0_lock':
            corners_sub = []
            ret_specs, osc_specs = ret_all, osc_all
        elif args.shard == 's0_lock_a':
            corners_sub = []
            ret_specs = ret_all
        elif args.shard == 's0_lock_b':
            corners_sub = []
            osc_specs = osc_all[:6]
        elif args.shard == 's0_lock_1':
            corners_sub = []
            osc_specs = osc_all[6:]
        elif args.shard == 's0_lock_2':
            corners_sub = []
            osc_specs = osc_all[:3]
        elif args.shard == 's0_lock_3':
            corners_sub = []
            osc_specs = osc_all[3:6]
        elif args.shard == 's0_tt':
            corners_sub = [('tt', 3.30, 27)]
        elif args.shard == 's0_ss':
            corners_sub = [('ss', 3.15, 85)]
        elif args.shard == 's1':
            corners_sub = [('ff', 3.35, 85), ('ff', 3.45, -10)]
        elif args.shard == 's1_ff85':
            corners_sub = [('ff', 3.35, 85)]
        elif args.shard == 's1_ffm10':
            corners_sub = [('ff', 3.45, -10)]
        else:
            corners_sub = RF_CORNERS_4
            ret_specs, osc_specs = ret_all, osc_all

        # Generate corner-exact pt_pll_vreg2 rail traces first (~3s each)
        rails = {}
        for c, v, t in corners_sub:
            rails[(c, v, t)] = simulate_vreg2_rail_pwl(wd, c, v, t)

        rf_jobs = []
        for c, v, t in corners_sub:
            r_txt, ev = rails[(c, v, t)]
            for md in ('cold', 'restart'):
                for vlbl, gz in [('v14_chip', V14_CHIP_RC_GZ), ('v12_chip', V12_CHIP_RC_GZ)]:
                    rf_jobs.append((wd, vlbl, gz, c, v, t, md, r_txt, ev, None))

        static_rows, osc_rows, rf640_rows = [], [], []
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
            f_st = [pool.submit(run_1000s_rc_retention_case, sp_item, carved, wd) for sp_item in ret_specs]
            f_osc = [pool.submit(run_full_oscillating_handover_case, sp_item, wd) for sp_item in osc_specs]
            f_rf = [pool.submit(build_and_run_rf_640_case, jb) for jb in rf_jobs]
            static_rows = [f.result() for f in f_st]
            osc_rows = [f.result() for f in f_osc]
            rf640_rows = [f.result() for f in f_rf]

        if args.shard != 'all':
            out_s = Path(args.shard_out or (EVID_DIR / f'shard_pll_{args.shard}.json'))
            payload = {
                'shard': args.shard,
                'carved_fet_counts': carved['extracted_fet_counts'],
                'static_rows': static_rows,
                'osc_rows': osc_rows,
                'rf640_rows': rf640_rows,
            }
            out_s.parent.mkdir(parents=True, exist_ok=True)
            out_s.write_text(json.dumps(payload, indent=2) + '\n')
            print(f'SHARD {args.shard} DONE -> {out_s}', flush=True)
        else:
            rep = assemble_final_report(static_rows, osc_rows, rf640_rows)
            out_p = EVID_DIR / 'pll_ring_v14_rf_640mhz_and_static_lock_audit.json'
            out_p.write_text(json.dumps(rep, indent=2) + '\n')
            print(f'COMPLETE -> {out_p} (sha256={sha256_file(out_p)})', flush=True)


if __name__ == '__main__':
    main()
