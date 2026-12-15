#!/usr/bin/env python3
"""Closed-loop WRX-01 2.4 Gb/s (+300 ppm = 2.40072 Gb/s) PRBS7 verification:
- Unforced V11 pll_ring_kx2_vf R+C ring (scratch/v11/floor/vf.rc.spice.gz, NO .ic/VPRE/SPRE/uic):
  * Realizes .option rshunt=1e10 explicitly on off-PMOS internal cascode node a_23087_n20432.t0 for non-XSPICE KLU builds
  * 0..950 ns: pfd_mode=1 (VPFD=3.3 V), unforced ring starts from pure DC operating point and locks to 37.5 MHz * 16 = 600 MHz (settling 17 pF VZ loop cap)
  * 950 ns: hardware pfd_mode 1->0 hand-over (pt_cdr asserts HOLD_PLL -> 3.3 V, activates r13 integral OTA) + VVEN 0->1
  * 950..1740 ns: closed-loop Alexander bang-bang CDR pulls in from -2,529 ppm to +300 ppm line and locks phase
  * 1740..2660 ns: >= 2,092 checked bits scored by wired_match.py's direct & linear samplers (recurrence + best-of-127 PRBS7 rotation)
- Front-end stimulus: width-aware drawn 147-ohm TX -> 10 cm FR4 -> P2 COB -> R-aware pad_hspad + max-SPEF HSRX + R+C pt_ctle + pt_rxselect
- Three cases (vsel=00 differential wired CDR mode, VCM=0.45 V matching front-end common mode, exposing V11's ~27.4 mV D-vs-E offset split):
  1) v11_calibrated_n3_n5: V11 slicer.rc.spice with independent calibrated trims (D0..3 = n3, E0..3 = n5)
  2) v12_out_of_box_trim0: V12 slicer_v12.rc.spice.gz out-of-the-box with uniform zero trim (all 80 trim pins = 0)
  3) v12_swapped_neg_ctrl: V12 slicer_v12.rc.spice.gz with VINP/VINN swapped (negative control -> ~50% BER, ~1,000/2,092 errors)
"""
import os, re, sys, gzip, json, time, shutil, hashlib, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

SCR = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI')
REPO = Path('/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger')
PROJ = REPO / 'projects/programmable_transceiver_platform'
PDK = Path('/Users/rwalters/pdks/pdk-root/gf180mcuD')
NGSPICE = Path('/Users/rwalters/.local/bin/ngspice')

sys.path.insert(0, str(REPO / 'scratch/v9/cross-verification/wired-front-end'))
import score_loop as legacy

RING_GZ = REPO / 'scratch/v11/floor/vf.rc.spice.gz'
CDR_SP  = REPO / 'scratch/v6/wrx01/xk/cdr.rcfix.spice'
PTRIM_SP = PROJ / 'analog/wired_rx/generated/ptrim.ext.spice'
V11_SL_SP = PROJ / 'analog/wired_rx/generated/slicer.rc.spice'
V12_SL_GZ = PROJ / 'analog/wired_rx/generated/slicer_v12.rc.spice.gz'

FE_NPZ = SCR / 'wrx01_fe/sl_width_max_FE_tt.npz'
FE_JSON = SCR / 'wrx01_fe/fe_result.json'

LINE_RATE = 2400720000.0   # 2.4 Gb/s + 300 ppm
UI = 1.0 / LINE_RATE
TPWL_START = 930e-9        # begin periodic PRBS7 stimulus 20 ns prior to PFD->CDR hand-over
THOLD = 950e-9             # unforced PFD -> CDR hand-over after 17 pF VZ loop-filter cap settles
TSETTLE = 1740e-9          # start of >= 2,092-bit scoring window (790 ns after hand-over; full VZ integral pull-in completes by ~1662 ns)
TSTOP = 2660e-9            # ~2,208 bits available after TSETTLE (guarantees >= 2,092 even on unlocked neg ctrl)
MAXSTEP = 20e-12           # 83 steps per 600 MHz ring cycle, 21 steps per 416.5 ps UI
LIMIT_BITS = 2092

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

def get_ports_txt(txt: str, subckt_name: str) -> list[str]:
    m_s = re.search(rf'^\.subckt\s+{re.escape(subckt_name)}\s+([^\n]+(?:\n\+[^\n]+)*)', txt, re.M | re.I)
    if not m_s:
        raise ValueError(f'Missing .subckt {subckt_name}')
    raw = re.sub(r'\n\+', ' ', m_s.group(1))
    return [t for t in raw.split() if '=' not in t]

def mk_inst_txt(iname: str, subckt_name: str, txt: str, mapping: dict[str, str]) -> str:
    ports = get_ports_txt(txt, subckt_name)
    missing = [p for p in ports if p not in mapping]
    if missing:
        raise KeyError(f'{subckt_name} missing port mappings: {missing}')
    return f"{iname} {' '.join(mapping[p] for p in ports)} {subckt_name}"

def trim_pin_map(code_d: str, code_e: str) -> dict[str, str]:
    """Encode per-group coarse/fine trim codes like '0', 'n3', 'n5', 'n5f2', 'p2' into trim_<g>_<b>='vdd'|'0'."""
    bits = ('p0', 'p1', 'p2', 'n0', 'n1', 'n2', 'f0', 'f1', 'f2', 'f3')
    out = {}
    for g in ('d0', 'e0', 'd1', 'e1', 'd2', 'e2', 'd3', 'e3'):
        code = code_d if g.startswith('d') else code_e
        for b in bits:
            out[f'trim_{g}_{b}'] = '0'
        if code and code != '0':
            m_c = re.match(r'^([pn])([0-7])(?:f([0-9]+))?$', code)
            if not m_c:
                raise ValueError(f'Bad trim code: {code}')
            side, cval, fval = m_c.group(1), int(m_c.group(2)), int(m_c.group(3) or 0)
            for b in range(3):
                if (cval >> b) & 1:
                    out[f'trim_{g}_{side}{b}'] = 'vdd'
            for b in range(4):
                if (fval >> b) & 1:
                    out[f'trim_{g}_f{b}'] = 'vdd'
    return out

def pwl_delayed_r(node: str, vals: np.ndarray, ui: float, os_pts: int, tstart: float) -> str:
    tt = tstart + np.arange(len(vals) + 1) * ui / os_pts
    vv = np.append(vals, vals[0])
    v0 = float(vv[0])
    pts = f'0.00000e+00 {v0:.5f} ' + ' '.join(f'{a:.6e} {b:.5f}' for a, b in zip(tt, vv))
    return f'V{node.upper()} {node} 0 PWL({pts}) r={tstart:.6e}'

def build_case(wdir: Path, case_name: str, slicer_kind: str, code_d: str, code_e: str, swap_inputs: bool = False):
    if wdir.exists():
        shutil.rmtree(wdir)
    wdir.mkdir(parents=True)

    ring_raw_bytes = gzip.decompress(RING_GZ.read_bytes())
    assert sha256_bytes(ring_raw_bytes) == 'fb6d1fbc82aa83f07d0f3ad6e83ff3a6ad2ab43cad9e58b1ccf1833a44ad268d'
    # Explicitly realize .option rshunt=1e10 on the single off-PMOS internal cascode node for non-XSPICE KLU builds
    ring_txt = ring_raw_bytes.decode().replace('.ends', 'RSH_CASC a_23087_n20432.t0 VSS 1e10\n.ends', 1)
    assert 'RSH_CASC a_23087_n20432.t0 VSS 1e10' in ring_txt
    (wdir / 'pt_pll_ring.rc.spice').write_text(ring_txt)
    shutil.copyfile(CDR_SP, wdir / 'cdr.rcfix.spice')
    shutil.copyfile(PTRIM_SP, wdir / 'ptrim.ext.spice')

    if slicer_kind == 'v11':
        sl_bytes = V11_SL_SP.read_bytes()
        assert sha256_bytes(sl_bytes) == '75e4acfcfc6c72f6104c0a393b20ff95386c80bc6a6b5829d54a9eabed3cde9e'
        sl_fname = 'slicer.rc.spice'
    elif slicer_kind == 'v12':
        sl_bytes = gzip.decompress(V12_SL_GZ.read_bytes())
        assert sha256_bytes(sl_bytes) == '683fb29499534c63c9305e884ff69b98973ec9d86699d328c2b1449c5369fadb'
        sl_fname = 'slicer_v12.rc.spice'
    else:
        raise ValueError(slicer_kind)
    (wdir / sl_fname).write_bytes(sl_bytes)

    cdr_txt = CDR_SP.read_text()
    pt_txt  = PTRIM_SP.read_text()
    sl_txt  = sl_bytes.decode()

    sl_npz = np.load(FE_NPZ)
    assert abs(float(sl_npz['ui']) - UI) < 1e-18
    sp, sn = sl_npz['p'], sl_npz['n']
    if swap_inputs:
        sp, sn = sn, sp
    OS_SRC = len(sp) // 381
    OS_LOOP = 8
    step = OS_SRC // OS_LOOP
    assert OS_SRC == 64 and step == 8

    vdd, vreg = 3.3, 2.95
    fref = 37.5e6   # 600 MHz / 16

    rm = dict(
        REF='refp', EN='enr', N4='0', N8='0', HOLD='holdp', IBIAS='ribias',
        LOCK='lock', FBCK='fbck', REFO='refo', ATB_VCTRL='vctrl',
        N5='0', N10='0', BAND='vreg', VDD='vreg', VSS='0',
        **{f'PH{i}': f'ph{i}' for i in range(8)},
        **{f'KP{b}': ('vreg' if (4 >> b) & 1 else '0') for b in range(3)},   # KP = 4
        **{f'FU{i}': f'fu{i}' for i in range(4)},
        **{f'FD{i}': f'fd{i}' for i in range(4)},
    )
    cm = dict(
        VDD_PLL_SW='vdd', VSS='0', IBIAS='ib', cdr_en='en', pfd_mode='pfd', ref_sel='0',
        FUP='0', FDN='0', IB_PLL='ibp', HOLD_PLL='holdp', VCTRL='vctrl',
        REF_IN='ref', WCK_IN='0', REF_PLL='refp', atb_cdr_pbias='pb',
        otr0='0', otr1='0', otr2='0', otr3='0', otr4='0', otrs='0',
        g0='vdd', g1='vdd', g2='vdd',   # g = 7
        **{f'UP{i}': f'up{i}' for i in range(4)},
        **{f'DN{i}': f'dn{i}' for i in range(4)},
    )
    pm = {p: '0' for p in get_ports_txt(pt_txt, 'pt_ptrim')}
    pm.update(
        VDD_WIRE_SW='vdd', VSS='0', ptrim_en='en',
        **{f'PH{i}': f'ph{i}' for i in range(8)},
        **{f'CKP{i}': f'ckp{i}' for i in range(8)},
    )
    names = ('d0', 'e0', 'd1', 'e1', 'd2', 'e2', 'd3', 'e3')
    sm = {p: '0' for p in get_ports_txt(sl_txt, 'pt_slicer')}
    sm.update(
        VDD_WIRE_SW='vdd', VSS='0', slicer_en='en',
        SL_P='inp', SL_N='inn', QCK='qck',
        **{n.upper(): n for n in names},
        **{f'CKP{i}': f'ckp{i}' for i in range(8)},
        # Differential wired CDR mode (vsel = 00, VTAP=VTAN=VTBP=VTBN = 0.45 V)
        vsel_e0_0='0', vsel_e0_1='0',
        vsel_e1_0='0', vsel_e1_1='0',
        vsel_e2_0='0', vsel_e2_1='0',
        vsel_e3_0='0', vsel_e3_1='0',
        VTAP='vcm', VTAN='vcm', VTBP='vcm', VTBN='vcm',
    )
    sm.update(trim_pin_map(code_d, code_e))

    dig = ['.model swa sw vt=1.65 vh=0.2 ron=500 roff=1e12', f'BQB qckb 0 V={vdd}-v(qck)']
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
    for v, expr in votes.items():
        dig += [f'BR{v} r{v} 0 V=v(ven)*({expr})', f'SV{v} r{v} v{v}_0 qckb 0 swa', f'CV{v} v{v}_0 0 20f']
        prev = f'v{v}_0'
        for j in range(3):
            dig += [
                f'SM{v}_{j} {prev} m{v}_{j} qck 0 swa', f'CM{v}_{j} m{v}_{j} 0 20f',
                f'SS{v}_{j} m{v}_{j} v{v}_{j + 1} qckb 0 swa', f'CS{v}_{j} v{v}_{j + 1} 0 20f',
            ]
            prev = f'v{v}_{j + 1}'
        dig += [f'BD{v} {v}r 0 V={vdd}/(1+exp(-20*(v({prev})-0.5)))', f'RD{v} {v}r {v} 1k', f'CD{v} {v} 0 50f']

    deck_lines = [
        f'* WRX-01 closed-loop {case_name}',
        f'.include {PDK}/libs.tech/ngspice/design.ngspice',
        f'.lib {PDK}/libs.tech/ngspice/sm141064.ngspice typical',
        f'.lib {PDK}/libs.tech/ngspice/sm141064.ngspice res_typical',
        f'.lib {PDK}/libs.tech/ngspice/sm141064.ngspice diode_typical',
        '.option temp=27 gmin=1e-12 reltol=1e-3',
        '.include pt_pll_ring.rc.spice',
        '.include cdr.rcfix.spice',
        '.include ptrim.ext.spice',
        f'.include {sl_fname}',
        f'VDD vdd 0 {vdd}',
        f'VREG vreg 0 {vreg}',
        'RIB vdd ib 260k',
        'IRB vreg ribias PWL(0 0 10n 0 10.1n 10u)',
        f'VREF refs 0 PULSE(0 {vdd} 5n 200p 200p {0.5 / fref - 200e-12:.6e} {1 / fref:.6e})',
        'RREF refs ref 100',
        'CREF ref 0 10f',
        f'VEN ens 0 PWL(0 0 10n 0 22n {vdd})',
        'REN ens en 100',
        'CEN en 0 10f',
        f'VENR ensr 0 PWL(0 0 10n 0 22n {vreg})',
        'RENR ensr enr 100',
        'CENR enr 0 10f',
        # Unforced hardware PFD acquisition (0..950 ns) -> wired CDR hand-over at 950 ns (NO .ic, NO VPRE, NO SPRE, NO uic!)
        f'VPFD pfd 0 PWL(0 {vdd} {THOLD:.6e} {vdd} {THOLD + 1e-9:.6e} 0)',
        f'VVEN ven 0 PWL(0 0 {THOLD:.6e} 0 {THOLD + 1e-9:.6e} 1)',
        '.option rshunt=1e10',
        '.options klu',
        '.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10',
        'VIBP ibp ibpd 0',
        'XNBD ibpd ibpd 0 0 nfet_03v3 w=4u l=2u',
        'CRO refo 0 20f',
        'CLK lock 0 10f',
        'CFB fbck 0 10f',
        *[f'CL{i} ckp{i} 0 40f' for i in range(8)],
        *dig,
        *[f'RFU{i} up{i} fu{i} 1' for i in range(4)],
        *[f'RFD{i} dn{i} fd{i} 1' for i in range(4)],
        mk_inst_txt('XPLL', 'pt_pll_ring', ring_txt, rm),
        mk_inst_txt('XCDR', 'pt_cdr', cdr_txt, cm),
        mk_inst_txt('XPT', 'pt_ptrim', pt_txt, pm),
        mk_inst_txt('XSL', 'pt_slicer', sl_txt, sm),
        pwl_delayed_r('inp', sp[::step], UI, OS_LOOP, TPWL_START),
        pwl_delayed_r('inn', sn[::step], UI, OS_LOOP, TPWL_START),
        'VCM vcm 0 0.45',
        '.save v(qck) v(d0) v(d1) v(d2) v(d3) v(vctrl) v(ph0) v(ckp0) v(holdp) v(lock) v(up0) v(dn0) v(up1) v(dn1) v(up2) v(dn2) v(up3) v(dn3)',
        '.control',
        f'tran 10p {TSTOP:.6e} 0 {MAXSTEP:.6e}',
        'set wr_singlescale',
        'set numdgt=10',
        'let sup = v(up0)+v(up1)+v(up2)+v(up3)',
        'let sdn = v(dn0)+v(dn1)+v(dn2)+v(dn3)',
        'wrdata tran.txt v(qck) v(d0) v(d1) v(d2) v(d3) v(vctrl) sup sdn v(ph0) v(holdp) v(ckp0) v(lock)',
        'quit',
        '.endc',
        '.end',
        '',
    ]
    deck_txt = '\n'.join(deck_lines)
    assert '.ic ' not in deck_txt and 'VPRE ' not in deck_txt and 'SPRE ' not in deck_txt and ' uic' not in deck_txt
    (wdir / 'tb.cir').write_text(deck_txt)

    inputs = {
        'case': case_name,
        'slicer_kind': slicer_kind,
        'trim_d': code_d,
        'trim_e': code_e,
        'swap_inputs': swap_inputs,
        'vsel_mode': '00 (differential wired CDR mode, VCM=0.45 V)',
        'line_rate_bps': LINE_RATE,
        'tpwl_start_s': TPWL_START,
        'thold_s': THOLD,
        'tsettle_s': TSETTLE,
        'tstop_s': TSTOP,
        'maxstep_s': MAXSTEP,
        'ring_source_sha256': sha256_bytes(ring_raw_bytes),
        'ring_rshunt_note': 'Added RSH_CASC a_23087_n20432.t0 VSS 1e10 realizing .option rshunt=1e10 on off-PMOS cascode node for non-XSPICE KLU build',
        'sha256': {p.name: sha256_file(p) for p in sorted(wdir.iterdir()) if p.is_file()},
        'fe_npz_sha256': sha256_file(FE_NPZ),
    }
    (wdir / 'inputs.json').write_text(json.dumps(inputs, indent=2) + '\n')

def run_and_score(wdir: Path, out_case_dir: Path) -> dict:
    env = {**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}
    t0 = time.time()
    r = subprocess.run([str(NGSPICE), '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=wdir, env=env)
    dt_s = round(time.time() - t0, 1)
    log = (wdir / 'tb.cir.log').read_text()
    assert r.returncode == 0 and 'aborted' not in log and 'Error:' not in log, f'{wdir.name} failed:\n{log[-1200:]}'

    a = np.loadtxt(wdir / 'tran.txt')
    t = a[:, 0]
    assert np.isfinite(a).all() and a.shape[1] == 13 and t[0] < 10e-12 and abs(t[-1] - TSTOP) < 1e-11
    dt = np.diff(t)
    assert min(dt) >= 0 and max(dt) <= 21e-12

    def rises(col, v):
        y = a[:, col] - v
        i = np.flatnonzero((y[:-1] < 0) & (y[1:] >= 0))
        return t[i] - y[i] * np.diff(t)[i] / np.diff(y)[i]

    q = rises(1, 1.65)
    ph = rises(9, 1.475)
    ck = rises(11, 1.65)
    u = q[1:-1, None] + np.median(np.diff(q[q > TSETTLE])) * np.array([-0.05, -0.05, 0.45, 0.45])
    idx = t.searchsorted(u)
    assert idx.min() > 0 and idx.max() < len(t)

    direct = a[idx, np.arange(2, 6)]
    linear = np.stack([np.interp(u[:, i], t, a[:, 2 + i]) for i in range(4)], axis=1)

    if out_case_dir.exists():
        shutil.rmtree(out_case_dir)
    out_case_dir.mkdir(parents=True)
    np.savez_compressed(
        out_case_dir / 'events.npz',
        q=q, ph=ph, ck=ck, end=t[-1], rows=len(t),
        direct=direct, linear=linear,
        hold_after_handover_min=float(a[t > THOLD + 20e-9, 10].min()),
        lock_before_handover_max=float(a[(t >= THOLD - 100e-9) & (t <= THOLD), 12].max()),
        vctrl_handover_V=float(np.interp(THOLD, t, a[:, 6])),
        vctrl_end_V=float(a[-1, 6]),
    )

    window = np.repeat(q[1:-1] > TSETTLE, 4)
    ck_win = ck[ck > TSETTLE]
    phase = ck_win * LINE_RATE % 1.0
    span = float(np.ptp((phase - np.angle(np.mean(np.exp(2j * np.pi * phase))) / (2 * np.pi) + 0.5) % 1.0))

    ph_pre = ph[(ph >= THOLD - 60e-9) & (ph < THOLD)]
    prevote_ppm = float(((len(ph_pre) - 1) / np.ptp(ph_pre) * 4.0 / LINE_RATE - 1.0) * 1e6)
    ph_end = ph[(ph >= TSTOP - 400e-9) & (ph < TSTOP)]
    end_ppm = float(((len(ph_end) - 1) / np.ptp(ph_end) * 4.0 / LINE_RATE - 1.0) * 1e6)

    hold_min = float(a[t > THOLD + 20e-9, 10].min())
    sup_mean = float(np.mean(a[t > TSETTLE, 7]))
    sdn_mean = float(np.mean(a[t > TSETTLE, 8]))

    res = dict(
        case=wdir.name,
        runtime_s=dt_s,
        rows=int(len(t)),
        max_step_ps=round(float(dt.max() * 1e12), 3),
        available_bits=int(window.sum()),
        prevote_ppm_vs_line=round(prevote_ppm, 2),
        end_ppm_vs_line=round(end_ppm, 2),
        phase_span_ui=round(span, 4),
        hold_min_after_handover_V=round(hold_min, 4),
        lock_before_handover_V=round(float(a[(t >= THOLD - 100e-9) & (t <= THOLD), 12].max()), 4),
        vctrl_handover_V=round(float(np.interp(THOLD, t, a[:, 6])), 4),
        vctrl_end_V=round(float(a[-1, 6]), 4),
        vote_sum_up_mean_V=round(sup_mean, 4),
        vote_sum_dn_mean_V=round(sdn_mean, 4),
        trace_sha256=sha256_file(wdir / 'tran.txt'),
        events_sha256=sha256_file(out_case_dir / 'events.npz'),
        inputs=json.loads((wdir / 'inputs.json').read_text()),
    )
    for method, arr in (('direct', direct), ('linear', linear)):
        x = (arr > 1.65).ravel()
        indices = np.flatnonzero(window)[:LIMIT_BITS]
        assert len(indices) == LIMIT_BITS and indices[0] >= 7
        rec_err = int(np.count_nonzero(x[indices] ^ x[indices - 7] ^ x[indices - 6]))
        mismatches, rotation = legacy.sequence_errors(x[indices])
        res[method] = dict(
            checked=int(len(indices)),
            recurrence_errors=rec_err,
            prbs7_mismatches=int(mismatches),
            ber=round(mismatches / len(indices), 6),
            best_rotation=int(rotation),
            passes_numeric_limits=bool(
                len(indices) == LIMIT_BITS
                and rec_err == 0
                and mismatches == 0
                and abs(end_ppm) < 300.0
                and span < 0.35
                and hold_min > 2.9
            ),
        )
    (out_case_dir / 'metrics.json').write_text(json.dumps(res, indent=2) + '\n')
    print(f"[{wdir.name}] dt={dt_s}s avail={res['available_bits']} end_ppm={res['end_ppm_vs_line']} "
          f"span={res['phase_span_ui']} UI direct={res['direct']} linear={res['linear']}", flush=True)
    return res

if __name__ == '__main__':
    WROOT = SCR / 'wrx01_runs'
    DEST = REPO / 'scratch/v12/slicer/wrx01'
    DEST.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FE_JSON, DEST / 'front_end_width_max_spef.json')

    specs = [
        ('v11_calibrated_n3_n5', 'v11', 'n3', 'n5', False),
        ('v12_out_of_box_trim0', 'v12', '0',  '0',  False),
        ('v12_swapped_neg_ctrl', 'v12', '0',  '0',  True),
    ]
    only = sys.argv[1:] if len(sys.argv) > 1 else [s[0] for s in specs]
    chosen = [s for s in specs if s[0] in only]
    for cname, sk, cd, ce, sw in chosen:
        build_case(WROOT / cname, cname, sk, cd, ce, sw)

    # Hard rule: at most 2 concurrent single-threaded ngspice jobs!
    results = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {cname: pool.submit(run_and_score, WROOT / cname, DEST / cname) for cname, *_ in chosen}
        for cname, fut in futs.items():
            results[cname] = fut.result()

    summary_path = DEST / 'summary.json'
    old = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    old['front_end'] = json.loads(FE_JSON.read_text())
    old.setdefault('cases', {}).update(results)
    summary_path.write_text(json.dumps(old, indent=2) + '\n')
    print("=== Saved scratch/v12/slicer/wrx01/summary.json ===", flush=True)
