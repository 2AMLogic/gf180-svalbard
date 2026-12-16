#!/usr/bin/env python3
"""Closed-loop WRX-01 2.4 Gb/s (+300 ppm = 2.40072 Gb/s) PRBS7 verification at 2,092 and 10,000 bits:
- Unforced V11 pt_pll_ring R+C ring (scratch/v11/floor/vf.rc.spice.gz, shipped GDS 3b2023c9..., NO .ic/VPRE/SPRE/uic):
  * Realizes .option rshunt=1e10 explicitly on off-PMOS internal cascode node a_23087_n20432.t0 for non-XSPICE KLU builds
  * 0..950 ns: pfd_mode=1 (VPFD=3.3 V), unforced ring starts from pure DC operating point and locks to 37.5 MHz * 16 = 600 MHz
  * 950 ns: hardware pfd_mode 1->0 hand-over (pt_cdr asserts HOLD_PLL -> 3.3 V, activates r13 integral OTA) + VVEN 0->1
  * 950..1740 ns: closed-loop Alexander bang-bang CDR pulls in from -2,529 ppm to +300 ppm line and locks phase
  * 1740..2660 ns (2,092-bit cases) or 1740..5940 ns (10,000-bit cases): checked bits scored by wired_match.py's
    direct & linear samplers (7-bit recurrence + best-of-127 nonzero PRBS7 rotation)
- Final wired chip-layout (DEF c26a9a5c, top_max.spef) front-end stimuli:
  1) width_max (scratch/v12/slicer/wrx01/sl_width_max_FE_tt.npz): width-aware drawn 147-ohm V9 TX -> 10 cm FR4 -> P2 COB ->
     R-aware pad_hspad + final-layout max-SPEF HSRX + R+C pt_ctle + pt_rxselect
  2) v6tx_v9max (scratch/v9/cross-verification/wired-front-end/max-FE_tt/sl_FE_tt.npz): archived V6 TX -> 10 cm FR4 -> P2 COB ->
     R-aware pad_hspad + final-layout max-SPEF HSRX + R+C pt_ctle + pt_rxselect
- Portable across local macOS and AWS Spot (repo-script-submit.py --image-profile sim --needs tool:ngspice --needs pdk:gf180mcuD).
"""
import gzip, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[4]
PROJ = REPO / 'projects/programmable_transceiver_platform'
PDK_ROOT = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root'))
PDK = PDK_ROOT / 'gf180mcuD' if (PDK_ROOT / 'gf180mcuD').exists() else PDK_ROOT
PATCHED_NG = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/tools/ngspice-47-diodefix/bin/ngspice')
NGSPICE = Path(
    os.environ.get('NGSPICE_BIN')
    or (str(PATCHED_NG) if PATCHED_NG.exists() else '')
    or shutil.which('ngspice')
    or '/Users/rwalters/.local/bin/ngspice'
)

sys.path.insert(0, str(REPO / 'scratch/v9/cross-verification/wired-front-end'))
import score_loop as legacy

RING_GZ = REPO / 'scratch/v11/floor/vf.rc.spice.gz'
CDR_SP = REPO / 'scratch/v6/wrx01/xk/cdr.rcfix.spice'
PTRIM_SP = PROJ / 'analog/wired_rx/generated/ptrim.ext.spice'
V11_SL_SP = PROJ / 'analog/wired_rx/generated/slicer.rc.spice'
V12_SL_GZ = PROJ / 'analog/wired_rx/generated/slicer_v12.rc.spice.gz'

FE_SOURCES = {
    'width_max': REPO / 'scratch/v12/slicer/wrx01/sl_width_max_FE_tt.npz',
    'v6tx_v9max': REPO / 'scratch/v9/cross-verification/wired-front-end/max-FE_tt/sl_FE_tt.npz',
}
FE_JSON = REPO / 'scratch/v12/slicer/wrx01/front_end_width_max_spef.json'

LINE_RATE = 2400720000.0   # 2.4 Gb/s + 300 ppm
UI = 1.0 / LINE_RATE
TPWL_START = 930e-9        # begin periodic PRBS7 stimulus 20 ns prior to PFD->CDR hand-over
THOLD = 950e-9             # unforced PFD -> CDR hand-over after 17 pF VZ loop-filter cap settles
TSETTLE = 1740e-9          # start of scoring window (790 ns after hand-over; full VZ integral pull-in completes by ~1662 ns)

# (case_name, slicer_kind, trim_d, trim_e, swap_inputs, fe_key, limit_bits, tstop_s, maxstep_s)
CASE_SPECS = {
    'v11_calibrated_n3_n5':            ('v11', 'n3', 'n5', False, 'width_max',   2092, 2660e-9, 20e-12),
    'v12_out_of_box_trim0':            ('v12', '0',  '0',  False, 'width_max',   2092, 2660e-9, 20e-12),
    'v12_swapped_neg_ctrl':            ('v12', '0',  '0',  True,  'width_max',   2092, 2660e-9, 20e-12),
    'v12_out_of_box_trim0_10k':        ('v12', '0',  '0',  False, 'width_max',  10000, 5940e-9, 20e-12),
    'v12_out_of_box_trim0_10k_ms25p':  ('v12', '0',  '0',  False, 'width_max',  10000, 5940e-9, 25e-12),
    'v12_swapped_neg_ctrl_10k':        ('v12', '0',  '0',  True,  'width_max',  10000, 6060e-9, 20e-12),
    'v12_swapped_neg_ctrl_10k_ms25p':  ('v12', '0',  '0',  True,  'width_max',  10000, 6060e-9, 25e-12),
    'v11_calibrated_n3_n5_10k':        ('v11', 'n3', 'n5', False, 'width_max',  10000, 5940e-9, 20e-12),
    'v11_untrimmed_trim0_2k':          ('v11', '0',  '0',  False, 'width_max',   2092, 2660e-9, 20e-12),
    'v12_v6tx_v9max_trim0_2k':         ('v12', '0',  '0',  False, 'v6tx_v9max',  2092, 2660e-9, 20e-12),
    'v12_v6tx_v9max_swap_2k':          ('v12', '0',  '0',  True,  'v6tx_v9max',  2092, 2660e-9, 20e-12),
    'v12_v6tx_v9max_trim0_10k':        ('v12', '0',  '0',  False, 'v6tx_v9max', 10000, 5940e-9, 20e-12),
    'v12_v6tx_v9max_trim0_10k_ms25p':  ('v12', '0',  '0',  False, 'v6tx_v9max', 10000, 5940e-9, 25e-12),
    'v12_v6tx_v9max_swap_10k':         ('v12', '0',  '0',  True,  'v6tx_v9max', 10000, 6060e-9, 20e-12),
    'v12_out_of_box_trim0_b0_2k':      ('v12', '0',  '0',  False, 'width_max',   2092, 3250e-9, 20e-12),
    'v12_out_of_box_trim0_b0_10k':     ('v12', '0',  '0',  False, 'width_max',  10000, 6550e-9, 20e-12),
    'v12_swapped_neg_ctrl_b0_2k':      ('v12', '0',  '0',  True,  'width_max',   2092, 3250e-9, 20e-12),
    'v12_out_of_box_trim0_otr16_2k':   ('v12', '0',  '0',  False, 'width_max',   2092, 2660e-9, 20e-12),
    'v12_out_of_box_trim0_otr16_10k':  ('v12', '0',  '0',  False, 'width_max',  10000, 5940e-9, 20e-12),
    'v12_swapped_neg_ctrl_otr16_2k':   ('v12', '0',  '0',  True,  'width_max',   2092, 2660e-9, 20e-12),
    'v12_v6tx_v9max_trim0_otr16_2k':   ('v12', '0',  '0',  False, 'v6tx_v9max',  2092, 2660e-9, 20e-12),
    'v12_v6tx_v9max_trim0_otr16_10k':  ('v12', '0',  '0',  False, 'v6tx_v9max', 10000, 5940e-9, 20e-12),
    'v12_v6tx_v9max_swap_otr16_2k':    ('v12', '0',  '0',  True,  'v6tx_v9max',  2092, 2660e-9, 20e-12),
}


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


def build_case(wdir: Path, case_name: str):
    slicer_kind, code_d, code_e, swap_inputs, fe_key, limit_bits, tstop, maxstep = CASE_SPECS[case_name]
    if wdir.exists():
        shutil.rmtree(wdir)
    wdir.mkdir(parents=True)

    ring_raw_bytes = gzip.decompress(RING_GZ.read_bytes())
    assert sha256_bytes(ring_raw_bytes) == 'fb6d1fbc82aa83f07d0f3ad6e83ff3a6ad2ab43cad9e58b1ccf1833a44ad268d'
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
    pt_txt = PTRIM_SP.read_text()
    sl_txt = sl_bytes.decode()

    fe_npz_path = FE_SOURCES[fe_key]
    sl_npz = np.load(fe_npz_path)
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

    band_net = '0' if '_b0_' in case_name else 'vreg'
    tsettle_case = 2300e-9 if '_b0_' in case_name else TSETTLE
    rm = dict(
        REF='refp', EN='enr', N4='0', N8='0', HOLD='holdp', IBIAS='ribias',
        LOCK='lock', FBCK='fbck', REFO='refo', ATB_VCTRL='vctrl',
        N5='0', N10='0', BAND=band_net, VDD='vreg', VSS='0',
        **{f'PH{i}': f'ph{i}' for i in range(8)},
        **{f'KP{b}': ('vreg' if (4 >> b) & 1 else '0') for b in range(3)},
        **{f'FU{i}': f'fu{i}' for i in range(4)},
        **{f'FD{i}': f'fd{i}' for i in range(4)},
    )
    otr_code = 16 if '_otr16_' in case_name else 0
    cm = dict(
        VDD_PLL_SW='vdd', VSS='0', IBIAS='ib', cdr_en='en', pfd_mode='pfd', ref_sel='0',
        FUP='0', FDN='0', IB_PLL='ibp', HOLD_PLL='holdp', VCTRL='vctrl',
        REF_IN='ref', WCK_IN='0', REF_PLL='refp', atb_cdr_pbias='pb',
        **{f'otr{b}': ('vdd' if (otr_code >> b) & 1 else '0') for b in range(5)},
        otrs='0',
        g0='vdd', g1='vdd', g2='vdd',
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

    saved_vecs = 'v(qck) v(d0) v(d1) v(d2) v(d3) v(vctrl) v(ph0) v(ckp0) v(holdp) v(lock) v(up0) v(dn0) v(up1) v(dn1) v(up2) v(dn2) v(up3) v(dn3)'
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
        f'.save {saved_vecs}',
        f'.tran 10p {tstop:.6e} 0 {maxstep:.6e}',
        '.end',
        '',
    ]
    deck_txt = '\n'.join(deck_lines)
    assert '.ic ' not in deck_txt and 'VPRE ' not in deck_txt and 'SPRE ' not in deck_txt and ' uic' not in deck_txt
    (wdir / 'tb.cir').write_text(deck_txt)
    ng_omp = str(int(os.environ.get('NGSPICE_OMP_THREADS', '1')))
    (wdir / '.spiceinit').write_text(f'set num_threads={ng_omp}\n')

    inputs = {
        'case': case_name,
        'slicer_kind': slicer_kind,
        'trim_d': code_d,
        'trim_e': code_e,
        'swap_inputs': swap_inputs,
        'front_end_key': fe_key,
        'front_end_npz': fe_npz_path.relative_to(REPO).as_posix(),
        'vsel_mode': '00 (differential wired CDR mode, VCM=0.45 V)',
        'line_rate_bps': LINE_RATE,
        'tpwl_start_s': TPWL_START,
        'thold_s': THOLD,
        'tsettle_s': tsettle_case,
        'c_pll_cdr_band': 0 if band_net == '0' else 1,
        'c_cdr_otr': otr_code,
        'tstop_s': tstop,
        'maxstep_s': maxstep,
        'limit_bits': limit_bits,
        'ring_gds_sha256': '3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f',
        'ring_source_sha256': sha256_bytes(ring_raw_bytes),
        'ring_rshunt_note': 'Added RSH_CASC a_23087_n20432.t0 VSS 1e10 realizing .option rshunt=1e10 on off-PMOS cascode node for non-XSPICE KLU build',
        'sha256': {p.name: sha256_file(p) for p in sorted(wdir.iterdir()) if p.is_file() and p.name != '.spiceinit'},
        'fe_npz_sha256': sha256_file(fe_npz_path),
    }
    (wdir / 'inputs.json').write_text(json.dumps(inputs, indent=2) + '\n')


def score_bit_window(arr: np.ndarray, window: np.ndarray, limit: int, end_ppm: float, span: float, hold_min: float) -> dict:
    x = (arr > 1.65).ravel()
    indices = np.flatnonzero(window)[:limit]
    assert len(indices) > 0 and indices[0] >= 7, f'Expected bits > 0, got {len(indices)} (avail={int(window.sum())})'
    rec_err = int(np.count_nonzero(x[indices] ^ x[indices - 7] ^ x[indices - 6]))
    mismatches, rotation = legacy.sequence_errors(x[indices])
    return dict(
        checked=int(len(indices)),
        recurrence_errors=rec_err,
        prbs7_mismatches=int(mismatches),
        ber=round(mismatches / len(indices), 6),
        best_rotation=int(rotation),
        passes_numeric_limits=bool(
            len(indices) == limit
            and rec_err == 0
            and mismatches == 0
            and abs(end_ppm) < 300.0
            and span < 0.35
            and hold_min > 2.9
        ),
    )


def load_raw_as_13col(raw_path: Path) -> np.ndarray:
    """Parse pure-batch ngspice binary rawfile into the canonical 13-column array:
    [time, qck, d0, d1, d2, d3, vctrl, sup, sdn, ph0, holdp, ckp0, lock].
    Streaming `-b -r tran.raw` avoids `.control` vector allocation in RAM (`0 MB` plot vector growth).
    """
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
    assert len(col_map) == n_vars, f'Parsed {len(col_map)} vars vs No. Variables={n_vars}'
    assert len(bin_bytes) == n_pts * n_vars * 8, f'Raw size {len(bin_bytes)} != {n_pts}*{n_vars}*8'
    mat = np.frombuffer(bin_bytes, dtype='<f8').reshape(n_pts, n_vars)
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
        mat[:, col_map['v(lock)']],
    ])


def run_and_score(wdir: Path, out_case_dir: Path, case_name: str) -> dict:
    _, _, _, _, _, limit_bits, tstop, maxstep = CASE_SPECS[case_name]
    ng_omp = str(int(os.environ.get('NGSPICE_OMP_THREADS', '1')))
    env = {**os.environ, 'OMP_NUM_THREADS': ng_omp, 'OPENBLAS_NUM_THREADS': '1'}
    t0 = time.time()
    r = subprocess.run([str(NGSPICE), '-b', '-r', 'tran.raw', '-o', 'tb.cir.log', 'tb.cir'], cwd=wdir, env=env)
    dt_s = round(time.time() - t0, 1)
    log = (wdir / 'tb.cir.log').read_text(errors='replace')
    assert r.returncode == 0 and 'aborted' not in log and 'Error:' not in log, f'{case_name} failed:\n{log[-1500:]}'

    a = load_raw_as_13col(wdir / 'tran.raw')
    t = a[:, 0]
    assert np.isfinite(a).all() and a.shape[1] == 13 and t[0] < 15e-12 and abs(t[-1] - tstop) < 1e-11
    dt = np.diff(t)
    assert min(dt) >= 0 and max(dt) <= maxstep + 1.1e-12

    def rises(col, v):
        y = a[:, col] - v
        i = np.flatnonzero((y[:-1] < 0) & (y[1:] >= 0))
        return t[i] - y[i] * np.diff(t)[i] / np.diff(y)[i]

    tsettle_case = 2300e-9 if '_b0_' in case_name else TSETTLE
    q = rises(1, 1.65)
    ph = rises(9, 1.475)
    ck = rises(11, 1.65)
    u = q[1:-1, None] + np.median(np.diff(q[q > tsettle_case])) * np.array([-0.05, -0.05, 0.45, 0.45])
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
    shutil.copy2(wdir / 'inputs.json', out_case_dir / 'inputs.json')
    (out_case_dir / 'tb.cir.gz').write_bytes(gzip.compress((wdir / 'tb.cir').read_bytes(), mtime=0))

    window = np.repeat(q[1:-1] > tsettle_case, 4)
    ck_win = ck[ck > tsettle_case]
    phase = ck_win * LINE_RATE % 1.0
    span = float(np.ptp((phase - np.angle(np.mean(np.exp(2j * np.pi * phase))) / (2 * np.pi) + 0.5) % 1.0))

    ph_pre = ph[(ph >= THOLD - 60e-9) & (ph < THOLD)]
    prevote_ppm = float(((len(ph_pre) - 1) / np.ptp(ph_pre) * 4.0 / LINE_RATE - 1.0) * 1e6)
    ph_end = ph[(ph >= tstop - 400e-9) & (ph < tstop)]
    end_ppm = float(((len(ph_end) - 1) / np.ptp(ph_end) * 4.0 / LINE_RATE - 1.0) * 1e6)

    hold_min = float(a[t > THOLD + 20e-9, 10].min())
    sup_mean = float(np.mean(a[t > tsettle_case, 7]))
    sdn_mean = float(np.mean(a[t > tsettle_case, 8]))

    res = dict(
        case=case_name,
        limit_bits=limit_bits,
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
        trace_sha256=sha256_file(wdir / 'tran.raw'),
        events_sha256=sha256_file(out_case_dir / 'events.npz'),
        tb_cir_gz_sha256=sha256_file(out_case_dir / 'tb.cir.gz'),
        inputs=json.loads((wdir / 'inputs.json').read_text()),
    )
    for method, arr in (('direct', direct), ('linear', linear)):
        res[method] = score_bit_window(arr, window, limit_bits, end_ppm, span, hold_min)
        if limit_bits > 2092:
            res[f'{method}_prefix_2092'] = score_bit_window(arr, window, 2092, end_ppm, span, hold_min)

    (out_case_dir / 'metrics.json').write_text(json.dumps(res, indent=2) + '\n')
    print(f"[{case_name}] dt={dt_s}s avail={res['available_bits']} end_ppm={res['end_ppm_vs_line']} "
          f"span={res['phase_span_ui']} UI direct={res['direct']} linear={res['linear']}", flush=True)
    return res


if __name__ == '__main__':
    wroot_env = os.environ.get('WRX01_WORK_DIR')
    cleanup_wroot = wroot_env is None
    WROOT = Path(wroot_env) if wroot_env else Path(tempfile.mkdtemp(prefix='wrx01-runs-'))
    DEST = Path(os.environ.get('WRX01_DEST_DIR', str(REPO / 'scratch/v12/slicer/wrx01')))
    DEST.mkdir(parents=True, exist_ok=True)

    raw_args = [x for x in sys.argv[1:] if x != '--skip-summary']
    skip_summary = '--skip-summary' in sys.argv[1:]
    chosen = raw_args if raw_args else [
        'v11_calibrated_n3_n5', 'v12_out_of_box_trim0', 'v12_swapped_neg_ctrl'
    ]
    for cname in chosen:
        if cname not in CASE_SPECS:
            raise SystemExit(f'Unknown case {cname!r}; valid: {sorted(CASE_SPECS)}')
        build_case(WROOT / cname, cname)

    try:
        results = {}
        with ThreadPoolExecutor(max_workers=min(2, len(chosen))) as pool:
            futs = {cname: pool.submit(run_and_score, WROOT / cname, DEST / cname, cname) for cname in chosen}
            for cname, fut in futs.items():
                results[cname] = fut.result()

        if not skip_summary:
            summary_path = DEST / 'summary.json'
            old = json.loads(summary_path.read_text()) if summary_path.exists() else {}
            if FE_JSON.exists():
                old['front_end'] = json.loads(FE_JSON.read_text())
            old.setdefault('cases', {}).update(results)
            summary_path.write_text(json.dumps(old, indent=2) + '\n')
            print('=== Updated scratch/v12/slicer/wrx01/summary.json ===', flush=True)
    finally:
        if cleanup_wroot:
            shutil.rmtree(WROOT, ignore_errors=True)
