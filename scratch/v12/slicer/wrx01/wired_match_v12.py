#!/usr/bin/env python3
"""Exact v6/v9/v11 bench setup (scratch/v11/peer/wired_match.py + fl6.py) on the final wired chip layout
for V12 pt_slicer (slicer_v12.rc.spice.gz, all 80 trim pins = 0) keeping V11 pt_pll_ring (GDS 3b2023c9):
  - Loop testbench derived directly from archived scratch/v9/cross-verification/wired-front-end/word-decks/FL_tt_slrc.cir.gz
    (verified SHA-256 against loop-results/FL_tt_slrc/completion.json)
  - Front-end stimuli on the final wired chip layout (DEF c26a9a5c + OpenRCX 6-route SPEF + pad_hspad + R+C pt_ctle + pt_rxselect):
      * v9max_fe     : scratch/v9/cross-verification/wired-front-end/max-FE_tt/sl_FE_tt.npz (v6 TX + 10 cm FR4 + top_max.spef, 257.00 mVppd eye)
      * v9min_fe     : scratch/v9/cross-verification/wired-front-end/min-FE_tt/sl_FE_tt.npz (v6 TX + 10 cm FR4 + top_min.spef, 460.49 mVppd eye)
      * width_max_fe : scratch/v12/slicer/wrx01/sl_width_max_FE_tt.npz (width-aware v9 TX + 10 cm FR4 + top_max.spef, 260.45 mVppd eye)
  - Ring: committed V11 C-only pt_pll_ring (scratch/v11/ring/rcx-vf/rcx/pt_pll_ring.conly.spice, SHA cafc950d...,
    extracted by Magic 8.3.678 conly.tcl from shipped V11 pll_ring.gds 3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f),
    calibrated at pre-vote target 600.18 MHz (2.40072 Gb/s / 4) just as v6 (1.1427 V) and v9 (1.1388 V) calibrated their rings.
  - Evaluates 2,092-bit (1.549 us) and 10,000-bit (4.870 us) closed-loop PRBS7 runs + swapped-polarity negative controls.
"""
import gzip, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np

if not __debug__:
    raise RuntimeError('assertions required')

REPO = Path(__file__).resolve().parents[4]
PROJ = REPO / 'projects/programmable_transceiver_platform'
FRONT = REPO / 'scratch/v9/cross-verification/wired-front-end'
sys.path.insert(0, str(FRONT))
import score_loop as legacy  # noqa: E402

PDK_ROOT = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root'))
PDK = PDK_ROOT / 'gf180mcuD' if (PDK_ROOT / 'gf180mcuD').exists() else PDK_ROOT

PATCHED_NG = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/tools/ngspice-47-diodefix/bin/ngspice')
NGSPICE = Path(
    os.environ.get('NGSPICE_BIN')
    or (str(PATCHED_NG) if PATCHED_NG.exists() else '')
    or shutil.which('ngspice')
    or '/opt/homebrew/bin/ngspice'
)

NG_OMP = str(int(os.environ.get('NGSPICE_OMP_THREADS', '1')))
ENV = {**os.environ, 'OMP_NUM_THREADS': NG_OMP, 'OPENBLAS_NUM_THREADS': '1'}

V11_RING_CONLY_SP = REPO / 'scratch/v11/ring/rcx-vf/rcx/pt_pll_ring.conly.spice'
V11_RING_CONLY_SHA = 'cafc950d1b1cffec8b31cff5ee372e6e926d7f78642ef73d21fdf65e1c821e97'
V11_RING_GDS_SHA = '3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f'

V9_RING_CONLY_SP = REPO / 'scratch/v11/peer/pll_ring_v9.spice'
V9_RING_CONLY_SHA = '5b3d7e23cb9584b33690bdf370349fefebf020db9131cff42404f391619d9c5f'
V9_RING_GDS_SHA = 'f66c85499a016c1b299924cf097e57cf720eb048fb5104248ab3651d20d426c0'
V9_CONLY_VCAL = 1.1388
V9_CONLY_TRIM0_VCAL = 1.1378

CDR_SP = REPO / 'scratch/v6/wrx01/xk/cdr.rcfix.spice'
PTRIM_SP = PROJ / 'analog/wired_rx/generated/ptrim.ext.spice'
V12_SLICER_GZ = PROJ / 'analog/wired_rx/generated/slicer_v12.rc.spice.gz'
V11_SLICER_SP = PROJ / 'analog/wired_rx/generated/slicer.rc.spice'

FE_NPZ = {
    'v9max_fe': FRONT / 'max-FE_tt/sl_FE_tt.npz',
    'v9min_fe': FRONT / 'min-FE_tt/sl_FE_tt.npz',
    'width_max_fe': REPO / 'scratch/v12/slicer/wrx01/sl_width_max_FE_tt.npz',
}

LINE_RATE = 2400720000.0
UI = 1.0 / LINE_RATE
# Shipped V11 pt_pll_ring (GDS 3b2023c9) includes pt_vfloor (XFL 8u/1u NMOS follower onto ATB_VCTRL), which sources
# +25.3 nA at VCTRL=1.158 V (BAND=1 C-only 600 MHz point) > pt_cdr's 11.53 nA max 4-lane DN sink (5.81 nA PRBS7 limit).
# Setting c_pll_cdr_band = 0 (BAND=0, power-on reset default in pt_chip.sv) places 600.18 MHz at VCTRL=1.36948 V
# (above pt_vfloor's 1.24 V cutoff -> 0.00 nA floor leakage!).
# Under FL_tt_slrc's `.tran ... uic`, pt_cdr's internal PMOS mirror bus charges over 0..3,400 ns (+2.52 mV on VCTRL)
# before the integral OTA wakes up at ~3,400 ns; aiming FLL handover slow at 1.3941 V (-1.20 mV below 1.3953 V)
# centers VCTRL symmetrically inside the [1.36820 V, 1.37111 V] FU/FD proportional lock window across both 2,092 and 10,000 bits.
V11_CONLY_VCAL = float(os.environ.get('V11_CONLY_VCAL', '1.3941'))
# Setting c_pll_cdr_kp = 7 (KP0=KP1=KP2=vreg, max 3-bit proportional header-steering gain in pt_pll_ring_ft)
# with c_pll_cdr_band = 0 expands the PRBS7 FU/FD proportional lock window from 2.91 mV (KP=4) to 5.68 mV (8,232 ppm:
# FU=+4,089 ppm, FD=-4,143 ppm around 0 ppm vcal=1.3935 V) -- >2.2x wider than pt_cdr's +2.52 mV uic startup drift.
V11_CONLY_KP7_VCAL = float(os.environ.get('V11_CONLY_KP7_VCAL', '1.3926'))
V11_CONLY_KP5_VCAL = float(os.environ.get('V11_CONLY_KP5_VCAL', '1.3937'))
V11_CONLY_OTR31_VCAL = float(os.environ.get('V11_CONLY_OTR31_VCAL', '1.3945'))

# (slicer_kind, ring_mode, fe_key, swap_inputs, limit_bits, tstop_s)
CASES = {
    'v12_v9max_fe_2k':            ('v12', 'v11_b0',       'v9max_fe',     False,  2092, 1.549e-6),
    'v12_v9max_fe_10k':           ('v12', 'v11_b0',       'v9max_fe',     False, 10000, 4.870e-6),
    'v12_v9max_fe_swap_2k':       ('v12', 'v11_b0',       'v9max_fe',     True,   2092, 1.549e-6),
    'v12_v9max_fe_swap_10k':      ('v12', 'v11_b0',       'v9max_fe',     True,  10000, 4.870e-6),
    'v12_otr31_v9max_fe_2k':      ('v12', 'v11_b0_otr31', 'v9max_fe',     False,  2092, 1.549e-6),
    'v12_otr31_v9max_fe_10k':     ('v12', 'v11_b0_otr31', 'v9max_fe',     False, 10000, 4.870e-6),
    'v12_otr31_v9max_fe_swap_2k': ('v12', 'v11_b0_otr31', 'v9max_fe',     True,   2092, 1.549e-6),
    'v12_v9ring_cal_max_fe_2k':      ('v12', 'v9_b1_cal', 'v9max_fe',     False,  2092, 1.549e-6),
    'v12_v9ring_cal_max_fe_10k':     ('v12', 'v9_b1_cal', 'v9max_fe',     False, 10000, 4.870e-6),
    'v12_v9ring_cal_max_fe_swap_2k': ('v12', 'v9_b1_cal', 'v9max_fe',     True,   2092, 1.549e-6),
    'v12_kp5_v9max_fe_2k':        ('v12', 'v11_b0_kp5', 'v9max_fe',     False,  2092, 1.549e-6),
    'v12_kp5_v9max_fe_10k':       ('v12', 'v11_b0_kp5', 'v9max_fe',     False, 10000, 4.870e-6),
    'v12_kp5_v9max_fe_swap_2k':   ('v12', 'v11_b0_kp5', 'v9max_fe',     True,   2092, 1.549e-6),
    'v12_kp5_v9max_fe_swap_10k':  ('v12', 'v11_b0_kp5', 'v9max_fe',     True,  10000, 4.870e-6),
    'v12_kp7_v9max_fe_2k':        ('v12', 'v11_b0_kp7', 'v9max_fe',     False,  2092, 1.549e-6),
    'v12_kp7_v9max_fe_10k':       ('v12', 'v11_b0_kp7', 'v9max_fe',     False, 10000, 4.870e-6),
    'v12_kp7_v9max_fe_swap_2k':   ('v12', 'v11_b0_kp7', 'v9max_fe',     True,   2092, 1.549e-6),
    'v12_kp7_v9max_fe_swap_10k':  ('v12', 'v11_b0_kp7', 'v9max_fe',     True,  10000, 4.870e-6),
    'v12_v9min_fe_2k':            ('v12', 'v11_b0',     'v9min_fe',     False,  2092, 1.549e-6),
    'v12_v9min_fe_10k':           ('v12', 'v11_b0', 'v9min_fe',     False, 10000, 4.870e-6),
    'v12_width_max_fe_2k':        ('v12', 'v11_b0', 'width_max_fe', False,  2092, 1.549e-6),
    'v12_width_max_fe_10k':       ('v12', 'v11_b0', 'width_max_fe', False, 10000, 4.870e-6),
    'v12_width_max_swap_2k':      ('v12', 'v11_b0', 'width_max_fe', True,   2092, 1.549e-6),
    'v12_v9ring_max_fe_2k':       ('v12', 'v9_b1',  'v9max_fe',     False,  2092, 1.549e-6),
    'v12_v9ring_max_fe_10k':      ('v12', 'v9_b1',  'v9max_fe',     False, 10000, 4.870e-6),
    'v12_v9ring_max_fe_swap_2k':  ('v12', 'v9_b1',  'v9max_fe',     True,   2092, 1.549e-6),
    'v12_v9ring_max_fe_swap_10k': ('v12', 'v9_b1',  'v9max_fe',     True,  10000, 4.870e-6),
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pwl_r(node: str, vals: np.ndarray, ui: float, os_: int = 16) -> str:
    tt = np.arange(len(vals) + 1) * ui / os_
    vv = np.append(vals, vals[0])
    pts = ' '.join(f'{a:.5e} {b:.5f}' for a, b in zip(tt, vv))
    return f'V{node.upper()} {node} 0 PWL({pts}) r=0'


def parse_raw(raw_path: Path) -> tuple[dict[str, int], np.ndarray]:
    raw_bytes = raw_path.read_bytes()
    hdr_bytes, bin_bytes = raw_bytes.split(b'Binary:\n', 1)
    hdr_txt = hdr_bytes.decode('latin1')
    n_vars = int(re.search(r'^No\.\s*Variables:\s*(\d+)', hdr_txt, re.M).group(1))
    n_pts = int(re.search(r'^No\.\s*Points:\s*(\d+)', hdr_txt, re.M).group(1))
    var_sec = hdr_txt.split('Variables:\n', 1)[1].strip().splitlines()
    col_map = {}
    for line in var_sec:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0].isdigit():
            col_map[parts[1].lower()] = int(parts[0])
    assert len(col_map) == n_vars and len(bin_bytes) == n_pts * n_vars * 8
    mat = np.frombuffer(bin_bytes, dtype='<f8').reshape(n_pts, n_vars)
    return col_map, mat


def load_raw_as_12col(raw_path: Path) -> np.ndarray:
    """Parse pure-batch ngspice binary rawfile into wired_match.py's canonical 12-column array:
    [time, qck, d0, d1, d2, d3, vctrl, sup, sdn, ph0, holdp, ckp0].
    """
    col_map, mat = parse_raw(raw_path)
    sup = mat[:, col_map['v(up0)']] + mat[:, col_map['v(up1)']] + mat[:, col_map['v(up2)']] + mat[:, col_map['v(up3)']]
    sdn = mat[:, col_map['v(dn0)']] + mat[:, col_map['v(dn1)']] + mat[:, col_map['v(dn2)']] + mat[:, col_map['v(dn3)']]
    return np.column_stack([
        mat[:, col_map['time']],
        mat[:, col_map['v(qck)']],
        mat[:, col_map['v(d0)']],
        mat[:, col_map['v(d1)']],
        mat[:, col_map['v(d2)']],
        mat[:, col_map['v(d3)']],
        mat[:, col_map['v(vctrl)']],
        sup,
        sdn,
        mat[:, col_map['v(ph0)']],
        mat[:, col_map['v(holdp)']],
        mat[:, col_map['v(ckp0)']],
    ])


def calibrate_v11_conly_vcal(tol_ppm: float = 40.0) -> float:
    """Fast secant calibration of pre-vote VCTRL on committed V11 pt_pll_ring.conly.spice + XCDR + XPTRIM
    so pre-vote ring frequency matches LINE_RATE / 4 (600.18 MHz) within +-tol_ppm before votes enable at 450 ns.
    """
    assert sha256_file(V11_RING_CONLY_SP) == V11_RING_CONLY_SHA
    orig = legacy.test_deck('FL_tt', n5=False).decode()
    orig = orig.replace('/foss/pdks/gf180mcuD', str(PDK)).replace('.include pll_ring_v9.spice', '.include pt_pll_ring.conly.spice')
    old_xpll = 'XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg fu0 fu1 fu2 fu3 fd0 fd1 fd2 fd3 vreg vreg 0 pt_pll_ring'
    new_xpll = 'XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg fu0 fu1 fu2 fu3 fd0 fd1 fd2 fd3 0 vreg 0 pt_pll_ring'
    assert orig.count(old_xpll) == 1
    orig = orig.replace(old_xpll, new_xpll, 1)
    lines = [l for l in orig.split('.control\n')[0].splitlines()
             if not l.startswith(('VINP ', 'VINN ', '.save ', '.include slicer.ext.spice', 'XSL '))]
    base_tb = '\n'.join(lines) + '\nVINP inp 0 0.4\nVINN inn 0 0.4\n.save v(ph0) v(ckp0) v(vctrl)\n.tran 5p 450n 0 4p uic\n.end\n'

    def eval_ppm(vc: float) -> float:
        vc = round(vc, 4)
        with tempfile.TemporaryDirectory(prefix='vcal-v11-') as d:
            w = Path(d)
            (w / 'tb.cir').write_text(base_tb.replace('1.1388', f'{vc:.4f}'))
            (w / '.spiceinit').write_text('set num_threads=1\n')
            shutil.copy2(V11_RING_CONLY_SP, w / 'pt_pll_ring.conly.spice')
            shutil.copy2(CDR_SP, w / 'cdr.rcfix.spice')
            shutil.copy2(PTRIM_SP, w / 'ptrim.ext.spice')
            r = subprocess.run([str(NGSPICE), '-b', '-r', 'tran.raw', '-o', 'tb.log', 'tb.cir'], cwd=w, env=ENV)
            assert r.returncode == 0, (w / 'tb.log').read_text()[-1000:]
            cmap, mat = parse_raw(w / 'tran.raw')
            t, y = mat[:, cmap['time']], mat[:, cmap['v(ph0)']] - 1.475
            i = np.flatnonzero((y[:-1] < 0) & (y[1:] >= 0))
            ph = t[i] - y[i] * np.diff(t)[i] / np.diff(y)[i]
            e = ph[(ph >= 350e-9) & (ph <= 450e-9)]
            ppm = float(((len(e) - 1) / np.ptp(e) * 4.0 / LINE_RATE - 1.0) * 1e6)
            print(f'[calibrate_vcal] vcal={vc:.4f} V -> [350..450ns] prevote_ppm={ppm:+.2f} ppm (vctrl_end={mat[-1, cmap["v(vctrl)"]]:.5f} V)', flush=True)
            return ppm

    v0 = V11_CONLY_VCAL
    p0 = eval_ppm(v0)
    if abs(p0) <= tol_ppm:
        return round(v0, 4)
    v1 = round(v0 - p0 / 1.4e6, 4)
    if abs(v1 - v0) < 0.002:
        v1 = round(v0 + 0.015, 4)
    p1 = eval_ppm(v1)
    for _ in range(4):
        if abs(p1) <= tol_ppm:
            return round(v1, 4)
        dv = -p1 * (v1 - v0) / (p1 - p0)
        dv = max(-0.08, min(0.08, dv))
        v2 = round(v1 + dv, 4)
        if v2 == v1:
            break
        v0, p0 = v1, p1
        v1, p1 = v2, eval_ppm(v2)
    assert abs(p1) <= 150.0, f'Calibration did not converge cleanly: vcal={v1:.4f} ppm={p1:+.2f}'
    return round(v1, 4)


def build_case(wdir: Path, case_name: str, vcal: float | None = None):
    slicer_kind, ring_mode, fe_key, swap_inputs, limit_bits, tstop = CASES[case_name]
    otr_code = 0
    if ring_mode == 'v11_b0':
        use_vcal = V11_CONLY_VCAL if vcal is None else vcal
        ring_sp = V11_RING_CONLY_SP
        ring_sha = V11_RING_CONLY_SHA
        ring_gds_sha = V11_RING_GDS_SHA
        ring_inc_name = 'pt_pll_ring.conly.spice'
        band_bit = 0
        kp_code = 4
    elif ring_mode == 'v11_b0_otr31':
        use_vcal = V11_CONLY_OTR31_VCAL if vcal is None else vcal
        ring_sp = V11_RING_CONLY_SP
        ring_sha = V11_RING_CONLY_SHA
        ring_gds_sha = V11_RING_GDS_SHA
        ring_inc_name = 'pt_pll_ring.conly.spice'
        band_bit = 0
        kp_code = 4
        otr_code = 31
    elif ring_mode == 'v11_b0_kp5':
        use_vcal = V11_CONLY_KP5_VCAL if vcal is None else vcal
        ring_sp = V11_RING_CONLY_SP
        ring_sha = V11_RING_CONLY_SHA
        ring_gds_sha = V11_RING_GDS_SHA
        ring_inc_name = 'pt_pll_ring.conly.spice'
        band_bit = 0
        kp_code = 5
    elif ring_mode == 'v11_b0_kp7':
        use_vcal = V11_CONLY_KP7_VCAL if vcal is None else vcal
        ring_sp = V11_RING_CONLY_SP
        ring_sha = V11_RING_CONLY_SHA
        ring_gds_sha = V11_RING_GDS_SHA
        ring_inc_name = 'pt_pll_ring.conly.spice'
        band_bit = 0
        kp_code = 7
    elif ring_mode in ('v9_b1', 'v9_b1_cal'):
        use_vcal = V9_CONLY_VCAL if ring_mode == 'v9_b1' else (V9_CONLY_TRIM0_VCAL if vcal is None else vcal)
        ring_sp = V9_RING_CONLY_SP
        ring_sha = V9_RING_CONLY_SHA
        ring_gds_sha = V9_RING_GDS_SHA
        ring_inc_name = 'pll_ring_v9.spice'
        band_bit = 1
        kp_code = 4
    else:
        raise ValueError(ring_mode)

    if wdir.exists():
        shutil.rmtree(wdir)
    wdir.mkdir(parents=True)

    assert sha256_file(ring_sp) == ring_sha

    # Verify archived v9 FL_tt_slrc deck SHA-256 (all 80 trim pins = 0!)
    orig_bytes = legacy.test_deck('FL_tt_slrc', n5=False)
    v9_comp = json.loads((FRONT / 'loop-results/FL_tt_slrc/completion.json').read_text())
    assert sha256_bytes(orig_bytes) == next(v for k, v in v9_comp['hashes'].items() if k.endswith('/tb.cir'))

    txt = orig_bytes.decode()
    txt = txt.replace('/foss/pdks/gf180mcuD', str(PDK))
    txt = txt.replace('.include pll_ring_v9.spice', f'.include {ring_inc_name}')
    if band_bit == 0:
        old_xpll = 'XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 0 0 vreg fu0 fu1 fu2 fu3 fd0 fd1 fd2 fd3 vreg vreg 0 pt_pll_ring'
        kp_toks = {4: '0 0 vreg', 5: 'vreg 0 vreg', 6: '0 vreg vreg', 7: 'vreg vreg vreg'}[kp_code]
        new_xpll = f'XPLL refp enr 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo vctrl 0 0 {kp_toks} fu0 fu1 fu2 fu3 fd0 fd1 fd2 fd3 0 vreg 0 pt_pll_ring'
        assert txt.count(old_xpll) == 1
        txt = txt.replace(old_xpll, new_xpll, 1)
    if otr_code != 0:
        old_xcdr = 'XCDR vdd 0 ib en pfd 0 vdd vdd vdd up0 up1 up2 up3 dn0 dn1 dn2 dn3 0 0 ibp holdp vctrl ref 0 refp pb 0 0 0 0 0 0 pt_cdr'
        otr_toks = ' '.join('vdd' if (otr_code >> b) & 1 else '0' for b in range(5)) + ' 0'
        new_xcdr = f'XCDR vdd 0 ib en pfd 0 vdd vdd vdd up0 up1 up2 up3 dn0 dn1 dn2 dn3 0 0 ibp holdp vctrl ref 0 refp pb {otr_toks} pt_cdr'
        assert txt.count(old_xcdr) == 1
        txt = txt.replace(old_xcdr, new_xcdr, 1)
    assert txt.count('1.1388') == 3
    txt = txt.replace('1.1388', f'{use_vcal:.4f}')

    sl_fname = 'slicer_v12.rc.spice' if slicer_kind == 'v12' else 'slicer.rc.spice'
    txt = txt.replace('.include slicer.rc.spice', f'.include {sl_fname}')

    # Map XSL positional connections from archived V11 slicer.rc.spice port order to target slicer port order by exact port name
    v11_ports, = [row.split()[2:] for row in V11_SLICER_SP.read_text().replace('\n+', ' ').splitlines() if row.startswith('.subckt pt_slicer ')]
    sl_bytes = gzip.decompress(V12_SLICER_GZ.read_bytes()) if slicer_kind == 'v12' else V11_SLICER_SP.read_bytes()
    sl_ports, = [row.split()[2:] for row in sl_bytes.decode().replace('\n+', ' ').splitlines() if row.startswith('.subckt pt_slicer ')]
    xsl_line, = [l for l in txt.splitlines() if l.startswith('XSL ') and l.endswith(' pt_slicer')]
    xsl_actual = xsl_line.split()[1:-1]
    assert len(v11_ports) == len(xsl_actual) and set(v11_ports) == set(sl_ports)
    pin_by_port = dict(zip(v11_ports, xsl_actual, strict=True))
    trims = {k: v for k, v in pin_by_port.items() if k.startswith('trim_')}
    assert len(trims) == 80 and all(v == '0' for v in trims.values())
    remapped_xsl = 'XSL ' + ' '.join(pin_by_port[p] for p in sl_ports) + ' pt_slicer'
    txt = txt.replace(xsl_line, remapped_xsl, 1)

    # Replace VINP / VINN with final wired chip-layout front-end capture (fl6.py 16 samples/UI)
    fe_path = FE_NPZ[fe_key]
    sl_fe = np.load(fe_path)
    ui_fe = float(sl_fe['ui'])
    assert abs(ui_fe - UI) < 1e-16, f'FE UI {ui_fe} != {UI}'
    sp_, sn_ = sl_fe['p'], sl_fe['n']
    os_fe = int(round(len(sp_) / 381))
    assert len(sp_) == 381 * os_fe and os_fe % 16 == 0
    step = os_fe // 16
    if swap_inputs:
        sp_, sn_ = sn_, sp_
    new_vinp = pwl_r('inp', sp_[::step], UI, 16)
    new_vinn = pwl_r('inn', sn_[::step], UI, 16)

    out_lines = []
    for line in txt.split('.control\n')[0].splitlines():
        if line.startswith('VINP '):
            out_lines.append(new_vinp)
        elif line.startswith('VINN '):
            out_lines.append(new_vinn)
        else:
            out_lines.append(line)
    out_lines += [f'.tran 5p {tstop:.3e} 0 4p uic', '.end', '']
    (wdir / 'tb.cir').write_text('\n'.join(out_lines))
    (wdir / '.spiceinit').write_text(f'set num_threads={NG_OMP}\n')

    shutil.copy2(ring_sp, wdir / ring_inc_name)
    shutil.copy2(CDR_SP, wdir / 'cdr.rcfix.spice')
    shutil.copy2(PTRIM_SP, wdir / 'ptrim.ext.spice')
    (wdir / sl_fname).write_bytes(sl_bytes)

    inputs = dict(
        case=case_name,
        bench='v6/v9/v11 wired_match.py loop bench (FL_tt_slrc.cir.gz structure, VCM=0.4 V, settle=675 ns)',
        slicer_kind=slicer_kind,
        ring_mode=ring_mode,
        c_pll_cdr_band=band_bit,
        c_pll_cdr_kp=kp_code,
        c_cdr_otr=otr_code,
        all_80_trim_pins_zero=True,
        swap_inputs=swap_inputs,
        front_end_key=fe_key,
        front_end_npz=fe_path.relative_to(REPO).as_posix(),
        front_end_npz_sha256=sha256_file(fe_path),
        ring_gds_sha256=ring_gds_sha,
        ring_conly_spice=ring_sp.relative_to(REPO).as_posix(),
        ring_conly_spice_sha256=ring_sha,
        calibration_V=round(use_vcal, 4),
        limit_bits=limit_bits,
        tstop_s=tstop,
        maxstep_s=4e-12,
        sha256={p.name: sha256_file(p) for p in sorted(wdir.iterdir()) if p.is_file() and p.name != '.spiceinit'},
    )
    (wdir / 'inputs.json').write_text(json.dumps(inputs, indent=2) + '\n')


def measure_events(dest: Path, limit: int, tstop: float) -> dict:
    """Exact scorer from scratch/v11/peer/wired_match.py lines 93-116."""
    with np.load(dest / 'events.npz') as data:
        q, ph, ck = (data[k] for k in ('q', 'ph', 'ck'))
        assert all(np.all(np.diff(v) > 0) for v in (q, ph, ck))
        assert limit in (2092, 10000)
        assert abs(float(data['end']) - tstop) < 1e-11
        window = np.repeat(q[:-2] > 675e-9, 4)
        phase = ck[ck > 675e-9] * LINE_RATE % 1.0
        span = float(np.ptp((phase - np.angle(np.mean(np.exp(2j * np.pi * phase))) / (2 * np.pi) + 0.5) % 1.0))
        edges_pre = ph[(ph >= 350e-9) & (ph < 450e-9)]
        prevote_ppm = float(((len(edges_pre) - 1) / np.ptp(edges_pre) * 4.0 / LINE_RATE - 1.0) * 1e6)
        edges_end = ph[(ph >= tstop - 400e-9) & (ph < tstop)]
        ppm = float(((len(edges_end) - 1) / np.ptp(edges_end) * 4.0 / LINE_RATE - 1.0) * 1e6)
        hold = float(data['hold_min'])
        result = dict(
            available=int(window.sum()),
            prevote_ppm=round(prevote_ppm, 3),
            end_ppm=round(ppm, 3),
            phase_span_ui=round(span, 5),
            hold_min_V=round(hold, 5),
        )
        for method in ('direct', 'linear'):
            x = (data[method] > 1.65).ravel()
            indices = np.flatnonzero(window)[:limit]
            assert len(indices) > 0 and indices[0] >= 7
            errors = int(np.count_nonzero(x[indices] ^ x[indices - 7] ^ x[indices - 6]))
            count, rotation = legacy.sequence_errors(x[indices])
            result[method] = dict(
                checked=len(indices),
                recurrence=errors,
                mismatches=count,
                ber=round(count / len(indices), 6),
                rotation=rotation,
                passes_numeric_limits=bool(
                    len(indices) == limit and not errors and not count and abs(ppm) < 300.0 and span < 0.35 and hold > 2.9
                ),
            )
            if limit == 10000:
                idx2k = np.flatnonzero(window)[:2092]
                e2k = int(np.count_nonzero(x[idx2k] ^ x[idx2k - 7] ^ x[idx2k - 6]))
                c2k, r2k = legacy.sequence_errors(x[idx2k])
                result[f'{method}_prefix_2092'] = dict(checked=len(idx2k), recurrence=e2k, mismatches=c2k, rotation=r2k)
        return result


def run_case(wdir: Path, dest: Path, case_name: str, vcal: float | None = None) -> dict:
    _, _, _, swap_inputs, limit_bits, tstop = CASES[case_name]
    build_case(wdir, case_name, vcal=vcal)
    t0 = time.time()
    r = subprocess.run([str(NGSPICE), '-b', '-r', 'tran.raw', '-o', 'tb.cir.log', 'tb.cir'], cwd=wdir, env=ENV)
    dt_s = round(time.time() - t0, 1)
    log = (wdir / 'tb.cir.log').read_text(errors='replace')
    assert r.returncode == 0 and 'aborted' not in log.lower() and 'Error:' not in log, f'{case_name} failed:\n{log[-1500:]}'

    a = load_raw_as_12col(wdir / 'tran.raw')
    t = a[:, 0]
    assert np.isfinite(a).all() and a.shape[1] == 12 and t[0] < 5e-12 and abs(t[-1] - tstop) < 1e-11
    dt = np.diff(t)
    assert min(dt) >= 0 and max(dt) <= 4.1e-12

    def rises(col, v):
        y = a[:, col] - v
        i = np.flatnonzero((y[:-1] < 0) & (y[1:] >= 0))
        return t[i] - y[i] * np.diff(t)[i] / np.diff(y)[i]

    q = rises(1, 1.65)
    u = q[1:-1, None] + np.median(np.diff(q)) * np.array([-0.05, -0.05, 0.45, 0.45])
    idx = t.searchsorted(u)
    assert idx.min() > 0 and idx.max() < len(t)

    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    np.savez_compressed(
        dest / 'events.npz',
        q=q, ph=rises(9, 1.475), ck=rises(11, 1.65),
        end=t[-1], rows=len(t),
        direct=a[idx, np.arange(2, 6)],
        linear=np.stack([np.interp(u[:, i], t, a[:, 2 + i]) for i in range(4)], axis=1),
        hold_min=a[t > 75e-9, 10].min(),
    )
    shutil.copy2(wdir / 'inputs.json', dest / 'inputs.json')
    (dest / 'tb.cir.gz').write_bytes(gzip.compress((wdir / 'tb.cir').read_bytes(), mtime=0))

    m = measure_events(dest, limit_bits, tstop)
    m.update(
        case=case_name,
        runtime_s=dt_s,
        rows=int(len(t)),
        max_step_ps=round(float(dt.max() * 1e12), 4),
        expected_pass=(not swap_inputs),
        trace_sha256=sha256_file(wdir / 'tran.raw'),
        events_sha256=sha256_file(dest / 'events.npz'),
        tb_cir_gz_sha256=sha256_file(dest / 'tb.cir.gz'),
    )
    (dest / 'metrics.json').write_text(json.dumps(m, indent=2) + '\n')
    print(f"[{case_name}] dt={dt_s}s avail={m['available']} prevote_ppm={m['prevote_ppm']} end_ppm={m['end_ppm']} "
          f"span={m['phase_span_ui']} UI direct={m['direct']} linear={m['linear']}", flush=True)
    if swap_inputs:
        assert not m['direct']['passes_numeric_limits'] and m['direct']['mismatches'] > limit_bits // 4, f'Swap control did not fail clearly on {case_name}: {m}'
        assert not m['linear']['passes_numeric_limits'] and m['linear']['mismatches'] > limit_bits // 4, f'Swap linear did not fail clearly on {case_name}: {m}'
    else:
        assert m['direct']['passes_numeric_limits'], f'Positive case failed on {case_name}: {m}'
        assert m['linear']['passes_numeric_limits'], f'Positive linear failed on {case_name}: {m}'
    return m


def verify_prefixes(dest_root: Path):
    for base_fe in ('v9max_fe', 'otr31_v9max_fe', 'v9ring_cal_max_fe', 'kp5_v9max_fe', 'kp5_v9max_fe_swap', 'kp7_v9max_fe', 'kp7_v9max_fe_swap', 'v9min_fe', 'width_max_fe', 'v9max_fe_swap', 'v9ring_max_fe', 'v9ring_max_fe_swap'):
        d2k = dest_root / f'v12_{base_fe}_2k'
        d10k = dest_root / f'v12_{base_fe}_10k'
        if (d2k / 'events.npz').exists() and (d10k / 'events.npz').exists():
            with np.load(d10k / 'events.npz') as actual, np.load(d2k / 'events.npz') as short:
                assert np.allclose(actual['q'][:len(short['q'])], short['q'], rtol=0, atol=1e-13)
                for method in ('direct', 'linear'):
                    p_act = actual[method][actual['q'][:-2] > 675e-9].ravel()[:2092] > 1.65
                    p_sht = short[method][short['q'][:-2] > 675e-9].ravel()[:2092] > 1.65
                    assert np.array_equal(p_act, p_sht), f'2,092-bit prefix mismatch on {base_fe} ({method})'
            print(f'=== Verified exact 2,092-bit prefix identity between {d2k.name} and {d10k.name} ===', flush=True)


def main():
    legacy.controls()
    args = sys.argv[1:]
    skip_prefix = '--skip-prefix' in args
    auto_cal = '--calibrate-vcal' in args
    vcal_arg = next((float(a.split('=', 1)[1]) for a in args if a.startswith('--vcal=')), None)
    dest_arg = next((a.split('=', 1)[1] for a in args if a.startswith('--dest-root=')), None)
    chosen = [a for a in args if not a.startswith('--')]

    if dest_arg:
        p_dest = Path(dest_arg)
        dest_root = p_dest if p_dest.is_absolute() else (REPO / p_dest)
    else:
        dest_root = REPO / 'scratch/v12/slicer/wrx01'
    if '--verify-prefixes-only' in args:
        verify_prefixes(dest_root)
        return

    vcal = calibrate_v11_conly_vcal() if auto_cal else vcal_arg
    if '--calibrate-only' in args:
        print(f'CALIBRATED_VCAL={(vcal if vcal is not None else V11_CONLY_VCAL):.4f}', flush=True)
        return

    if not chosen:
        chosen = ['v12_v9max_fe_2k', 'v12_v9max_fe_swap_2k', 'v12_v9max_fe_10k']

    wroot_env = os.environ.get('WM_WORK_DIR')
    cleanup = wroot_env is None
    wroot = Path(wroot_env) if wroot_env else Path(tempfile.mkdtemp(prefix='wired-match-v12-'))

    try:
        for cname in chosen:
            if cname not in CASES:
                raise SystemExit(f'Unknown case {cname}; valid: {sorted(CASES)}')
            run_case(wroot / cname, dest_root / cname, cname, vcal=vcal)

        if not skip_prefix:
            verify_prefixes(dest_root)
    finally:
        if cleanup:
            shutil.rmtree(wroot, ignore_errors=True)


if __name__ == '__main__':
    main()
