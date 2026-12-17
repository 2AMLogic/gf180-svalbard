#!/usr/bin/env python3
"""Post-RCX 8-Corner + MUTE85 + IR-Drop SPICE Certification Suite for V14 pt_rxmix_{i,q}_v14:
Enforces OMP_NUM_THREADS=1 and max_workers=2 across all 8 corners:
  TT/3.30V/27C, TT/3.30V/85C, FF/3.35V/22C, FF/3.35V/85C, FF/3.35V/-40C, SS/3.15V/32C, SS/3.15V/85C, SS/3.50V/85C.

Suites:
1. txbuf  -> evidence/txbuf_r6_and_supply_budget.json
   - Active {cml3, int2} across all 8 corners (hi_bias=0 standard RX + hi_bias=1 high-linearity check)
   - Muted {cml3_mute} & Disabled {disabled} supply current & RAIL_rf_rx / DXa chip ceiling budget verification
2. front  -> evidence/front_8corner.json
   - front.py RX front-end bench ({plus, minus, mute} x 8 corners = 24 cases, 480 LO cycles = 3,840 switch checks/case)
3. mute85 -> evidence/mute85_stability.json
   - {cml3_mute, int2_mute, lo_en0} x {0.0 mV, 5.0 mV} differential transient kicks across 7 corners (-40..85 C)
4. irdrop -> evidence/ir_drop_verification.json
   - front.py RX front-end under full LNA + 2x BBF + 2x RXMIX island load across {ideal_0ohm, target_5ohm_spec_rail, v14_predrawn_trunk_lt2ohm}
"""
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
REPO = HERE.parents[2]
RCX_DIR = HERE / 'rcx'
EVID_DIR = HERE / 'evidence'
EVID_DIR.mkdir(parents=True, exist_ok=True)

PDK = os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root') + '/gf180mcuD/libs.tech/ngspice'
NGSPICE = os.environ.get('NGSPICE', '/Users/rwalters/.local/bin/ngspice')

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

sys.path.insert(0, str(ANALOG / 'timing'))
sys.path.insert(0, str(V10))
import timing_flow as tf  # noqa: E402
import front  # noqa: E402
import stages  # noqa: E402

RCX_I_GZ = RCX_DIR / 'pt_rxmix_i_v14.rc.spice.gz'
RCX_Q_GZ = RCX_DIR / 'pt_rxmix_q_v14.rc.spice.gz'
assert RCX_I_GZ.exists() and RCX_Q_GZ.exists(), "Run assemble_and_certify_rxmix_v14.py first"
RCX_I_TXT = gzip.decompress(RCX_I_GZ.read_bytes()).decode()
RCX_Q_TXT = gzip.decompress(RCX_Q_GZ.read_bytes()).decode()

CORNERS_8 = [
    ('tt', 3.30, 27),
    ('tt', 3.30, 85),
    ('ff', 3.35, 22),
    ('ff', 3.35, 85),
    ('ff', 3.35, -40),
    ('ss', 3.15, 32),
    ('ss', 3.15, 85),
    ('ss', 3.50, 85),
]

CORNER_LIB = {
    'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
    'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
    'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def phasor_win(t, v, mhz, t0=40.0, dur=200.0):
    step = 0.008
    grid = t0 + step * np.arange(int(round(dur / step)))
    y = np.interp(grid, t, v)
    return complex(2.0 * np.mean(y * np.exp(-2j * np.pi * mhz * grid / 1000.0)))


def iq_win(t, iv, qv, mhz, t0=40.0, dur=200.0):
    i, q = [phasor_win(t, v, mhz, t0, dur) for v in (iv, qv)]
    return dict(
        i_peak_V=round(float(abs(i)), 6),
        q_peak_V=round(float(abs(q)), 6),
        q_minus_i_deg=round(float(np.angle(q * i.conjugate(), deg=True)), 2),
    )


def score_switches(t, x, t0, n_periods):
    edges = t.searchsorted(t0 + np.arange(n_periods + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    result = {}
    for ch in ('i', 'q'):
        for gate, rf, other in stages.paths(ch):
            gnode = f'x{ch}.lo_g{gate[-1]}'
            rfnode = ('rfo_' if ch == 'i' else 'rfq_') + rf[-1] + '_mx'
            drv = x[gnode] - np.minimum(x[rfnode], x[f'x{ch}.{other}'])
            y = drv[edges[0]:edges[-1]]
            bot = np.minimum.reduceat(y, idx)
            top = np.maximum.reduceat(y, idx)
            result[f'{ch}_{gate}_{rf}'] = dict(
                periods=int(len(bot)),
                misses=int(np.sum(bot > 0.50)),
                highest_minimum_V=round(float(np.max(bot)), 4),
                lowest_peak_V=round(float(np.min(top)), 4),
            )
    return result


def patch_corner_and_vdd(tb_text: str, corner: str, vdd: float, temp: int) -> str:
    c_map = CORNER_LIB[corner]
    t = tb_text.replace('/foss/pdks/gf180mcuD/libs.tech/ngspice/', PDK + '/')
    t = t.replace('.option temp=27 gmin=1e-12 reltol=1e-3',
                  f'.option klu temp={temp} method=trap reltol=1e-3 rshunt=1e11 gmin=1e-10')
    t = t.replace('.options sparse ', '.options ')
    t = t.replace('.temp 27', f'.temp {temp}')
    for old_c, new_c in zip(('typical', 'res_typical', 'diode_typical', 'mimcap_typical'), c_map):
        t = re.sub(rf'(\.lib\s+\S+sm141064\.ngspice\s+){old_c}\b', rf'\1{new_c}', t)
    out = []
    for l in t.splitlines():
        if re.match(r'^V\w+\s+\S+\s+0\s+3\.3\s*$', l):
            l = re.sub(r'3\.3\s*$', str(vdd), l)
        out.append(l)
    return '\n'.join(out) + '\n'


def build_external_contact_lo_subckt(lo_mode: str, vdd: float) -> str:
    parent = (OLD / 'distributed/matched-max/contact.spice').read_text()
    sub_body = (
        '.subckt external_contact_lo'
        + parent.split('.subckt external_contact_lo')[1].split('.ends external_contact_lo')[0]
        + '.ends external_contact_lo\n'
    )
    sub_lines = []
    for line in sub_body.splitlines():
        if line.startswith('VEXT '):
            v_ext = vdd if lo_mode in ('cml3', 'cml3_mute') else 0.0
            line = f'VEXT ext 0 {v_ext}'
        elif line.startswith('VINT '):
            v_int = vdd if lo_mode in ('cml3', 'cml3_mute', 'int2', 'int2_mute') else 0.0
            line = f'VINT int 0 {v_int}'
        elif line.startswith('VCSL '):
            v_csl = vdd if lo_mode in ('cml3', 'cml3_mute') else 0.0
            line = f'VCSL cmlsel 0 {v_csl}'
        elif line.startswith('VLI'):
            leg = line.split()[0][3:]
            if lo_mode == 'int2':
                ph = '1.0416666666666667e-10' if leg.startswith('q') else '0'
                amp = '0.6' if leg.endswith('p') else '-0.6'
                line = f'VLI{leg} loi{leg} 0 sin(1.7 {amp} 2400000000.0 {ph})'
            elif lo_mode == 'int2_mute':
                line = f'VLI{leg} loi{leg} 0 1.7'
        elif line.startswith('VS') and lo_mode in ('int2', 'int2_mute', 'cml3_mute', 'lo_en0', 'disabled'):
            toks = line.split()
            line = f'{toks[0]} {toks[1]} 0 0'
        elif line.startswith('XTXip '):
            sub_lines.append('XTXBUF tx_ip tx_in tx_qp tx_qn txlo_ip txlo_in txlo_qp txlo_qn vdd 0 pt_lo_txbuf')
            sub_lines.append('XTXip txd txlo_ip txs 0 nfet_03v3 w=10u l=0.28u m=4')
            sub_lines.append('Ctxlo_ip txlo_ip 0 20f')
            continue
        elif line.startswith(('XTXin ', 'XTXqp ', 'XTXqn ')):
            leg = line.split()[0][3:]
            sub_lines.append(f'XTX{leg} txd txlo_{leg} txs 0 nfet_03v3 w=10u l=0.28u m=4')
            sub_lines.append(f'Ctxlo_{leg} txlo_{leg} 0 20f')
            continue
        sub_lines.append(line)
    return '\n'.join(sub_lines)


# ==============================================================================
# SUITE 1: txbuf_r6 & Supply Budget Matrix across 8 corners
# ==============================================================================
def run_txbuf_case(job):
    wd_root, lo_mode, hi_bias, corner, vdd, temp = job
    tag = f'txbuf_{lo_mode}_hb{hi_bias}_{corner}_{vdd}_{temp}C'
    d = Path(wd_root) / tag
    d.mkdir(parents=True, exist_ok=True)

    for name in ('diff_clk_rx.ext.spice', 'refpad.spice', 'lo_ext.ext.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))
    (d / 'rxmix_i.spice').write_text(RCX_I_TXT)
    (d / 'rxmix_q.spice').write_text(RCX_Q_TXT)

    sub_lo = build_external_contact_lo_subckt('cml3_mute' if lo_mode == 'disabled' else lo_mode, vdd)
    c_map = CORNER_LIB[corner]
    enm_v = 0.0 if lo_mode == 'disabled' else vdd
    hib_v = vdd if hi_bias else 0.0
    rf_amp = 0.0 if lo_mode in ('cml3_mute', 'disabled') else 0.025

    deck = f"""* V14 Post-RCX txbuf_r6 + Supply Budget ({tag})
.option klu temp={temp} method=trap reltol=1e-3 rshunt=1e11 gmin=1e-10
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include lo_ext.ext.spice
.include diff_clk_rx.ext.spice
.include refpad.spice
.include lo_txbuf.ext.spice
.include rxmix_i.spice
.include rxmix_q.spice
{sub_lo}
VDD VDD 0 {vdd}
Vammi VDD VDD_rxi 0
Vammq VDD VDD_rxq 0
VVCM vcm 0 {vdd/2}
Vibs vib 0 {vdd}
Ib2 vib ib2 10u
Ib3 vib ib3 10u
Venm enm 0 {enm_v}
Vhib hib 0 {hib_v}
Vz zero 0 0
VRF_IP rfip_src vcm sin(0 {rf_amp} 2425e6)
VRF_IN rfin_src vcm sin(0 {-rf_amp} 2425e6)
VRF_QP rfqp_src vcm sin(0 {rf_amp} 2425e6)
VRF_QN rfqn_src vcm sin(0 {-rf_amp} 2425e6)
RRF_IP rfip_src rfo_p_mx 100
RRF_IN rfin_src rfo_n_mx 100
RRF_QP rfqp_src rfq_p_mx 100
RRF_QN rfqn_src rfq_n_mx 100
Xcontact_lo lip lin lqp lqn VDD external_contact_lo
XI rfo_p_mx rfo_n_mx lip lin bbi_p bbi_n ib2 enm zero zero zero zero zero zero zero avi abi hib VDD_rxi 0 pt_rxmix_i
XQ rfq_p_mx rfq_n_mx lqp lqn bbq_p bbq_n ib3 enm zero zero zero zero zero zero zero avq abq hib VDD_rxq 0 pt_rxmix_q
Cload_ip bbi_p 0 1p
Cload_in bbi_n 0 1p
Cload_qp bbq_p 0 1p
Cload_qn bbq_n 0 1p
.save v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(Vammi) i(Vammq) i(VDD)
.control
set num_threads=1
set wr_singlescale
option interp
tran 20p 85n 0n 20p
wrdata tran.txt v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(Vammi) i(Vammq) i(VDD)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'},
                       capture_output=True, text=True, timeout=120)
    dt = round(time.time() - t0, 1)
    assert p.returncode == 0 and (d / 'tran.txt').exists(), (tag, (p.stdout + p.stderr)[-600:])
    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = [
        'rfip', 'rfin', 'rfqp', 'rfqn', 'xip', 'xin', 'xqp', 'xqn', 'bbip', 'bbin', 'bbqp', 'bbqn',
        'gip', 'gin', 'gqp', 'gqn', 'lip', 'lin', 'lqp', 'lqn', 'vb', 'txip', 'txin', 'txqp', 'txqn',
        'ii', 'iq', 'ivdd',
    ]
    x = dict(zip(cols, data[:, 1:].T, strict=True))
    t_s, t_e = 45.0, 85.0
    w = (t >= t_s) & (t <= t_e)
    ii_ma = round(float(np.mean(x['ii'][w])) * 1e3, 4)
    iq_ma = round(float(np.mean(x['iq'][w])) * 1e3, 4)
    ipair_ma = round(ii_ma + iq_ma, 4)

    if lo_mode in ('cml3_mute', 'disabled'):
        worst_vgs = max(
            float(np.max((x[gk] - np.minimum(x[rfk], x[xk]))[w]))
            for gk, rfk, xk in [
                ('gip', 'rfip', 'xip'), ('gip', 'rfin', 'xin'), ('gin', 'rfip', 'xin'), ('gin', 'rfin', 'xip'),
                ('gqp', 'rfqp', 'xqp'), ('gqp', 'rfqn', 'xqn'), ('gqn', 'rfqp', 'xqn'), ('gqn', 'rfqn', 'xqp'),
            ]
        )
        res = dict(
            tag=tag, mode=lo_mode, hi_bias=hi_bias, corner=f'{corner}/{vdd}V/{temp}C',
            gate_max_V=round(float(max(np.max(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))), 6),
            gate_ripple_mVpp=round(float(max(np.ptp(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))) * 1000, 5),
            worst_switch_vgs_V=round(worst_vgs, 4),
            bb_ripple_mVpp=round(float(max(np.ptp((x['bbip'] - x['bbin'])[w]), np.ptp((x['bbqp'] - x['bbqn'])[w]))) * 1000, 5),
            i_rxmix_i_mA=ii_ma,
            i_rxmix_q_mA=iq_ma,
            i_rxmix_pair_mA=ipair_ma,
            sec=dt,
        )
        print('TXBUF:', json.dumps(res), flush=True)
        return res

    n_per = int(round((t_e - t_s) * 2.4))
    edges = t.searchsorted(t_s + np.arange(n_per + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    misses, paths_miss, worst_off, lowest_on = 0, 0, -999.0, 999.0
    for g_k, rf_k, x_k in [
        ('gip', 'rfip', 'xip'), ('gip', 'rfin', 'xin'), ('gin', 'rfip', 'xin'), ('gin', 'rfin', 'xip'),
        ('gqp', 'rfqp', 'xqp'), ('gqp', 'rfqn', 'xqn'), ('gqn', 'rfqp', 'xqn'), ('gqn', 'rfqn', 'xqp'),
    ]:
        drv = x[g_k] - np.minimum(x[rf_k], x[x_k])
        y = drv[edges[0]:edges[-1]]
        bot = np.minimum.reduceat(y, idx)
        top = np.maximum.reduceat(y, idx)
        m = int(np.sum(bot > 0.50))
        misses += m
        if m > 0:
            paths_miss += 1
        worst_off = max(worst_off, float(np.max(bot)))
        lowest_on = min(lowest_on, float(np.min(top)))

    grid = t_s + 0.005 * np.arange(int(round((t_e - t_s) / 0.005)))

    def ph(v, mhz):
        y = np.interp(grid, t, v)
        return complex(2 * np.mean(y * np.exp(-2j * np.pi * mhz * grid / 1000.0)))

    bbi = ph(x['bbip'] - x['bbin'], 25.0)
    bbq = ph(x['bbqp'] - x['bbqn'], 25.0)
    rf_in = ph(x['rfip'] - x['rfin'], 2425.0)
    txi = ph(x['txip'] - x['txin'], 2400.0)
    txq = ph(x['txqp'] - x['txqn'], 2400.0)

    res = dict(
        tag=tag, mode=lo_mode, hi_bias=hi_bias, corner=f'{corner}/{vdd}V/{temp}C',
        vb=round(float(np.mean(x['vb'][w])), 3),
        lo_pin_i_mVpk=round(abs(ph(x['lip'] - x['lin'], 2400.0)) * 1000, 1),
        lo_pin_q_mVpk=round(abs(ph(x['lqp'] - x['lqn'], 2400.0)) * 1000, 1),
        lo_gate_i_Vpp=round(float(np.ptp(x['gip'][w])), 3),
        lo_gate_q_Vpp=round(float(np.ptp(x['gqp'][w])), 3),
        paths_miss=paths_miss,
        total_misses=misses,
        total_checks=8 * n_per,
        miss=f'{paths_miss}/8 ({misses}/{8 * n_per})',
        vgs_off_V=round(worst_off, 4),
        vgs_on_V=round(lowest_on, 4),
        bb_i_mVpk=round(abs(bbi) * 1000, 2),
        bb_q_mVpk=round(abs(bbq) * 1000, 2),
        conv_gain_i_VV=round(abs(bbi) / abs(rf_in), 3),
        conv_gain_q_VV=round(abs(bbq) / abs(rf_in), 3),
        bb_qi_deg=round(float(np.angle(bbq * bbi.conjugate(), deg=True)), 2),
        txlo_min_vpp=round(min(float(np.ptp(x[k][w])) for k in ('txip', 'txin', 'txqp', 'txqn')), 3),
        txlo_qi_deg=round(float(np.angle(txq * txi.conjugate(), deg=True)), 2),
        i_rxmix_i_mA=ii_ma,
        i_rxmix_q_mA=iq_ma,
        i_rxmix_pair_mA=ipair_ma,
        ivdd_bench_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
        sec=dt,
    )
    print('TXBUF:', json.dumps(res), flush=True)
    assert misses == 0 and worst_off <= 0.50, res
    return res


# ==============================================================================
# SUITE 2: front.py 8-Corner x {plus, minus, mute} (24 cases, 3,840 checks/case)
# ==============================================================================
def run_front_case(job):
    wd_root, corner, vdd, temp, stim = job
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'front_v14_{corner}_{vdd}_{temp}C_{stim}'
    d = Path(wd_root) / tag
    front.generate(d, 'cml', stim, 'screen')
    (d / 'rxmix_i_det.spice').write_text(RCX_I_TXT)
    (d / 'rxmix_q_det.spice').write_text(RCX_Q_TXT)

    meta = json.loads((d / 'inputs.json').read_text())
    extra_nodes = ['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn']
    all_nodes = meta['analog_nodes'] + extra_nodes
    extra_vec = ' '.join(f'v({n})' for n in extra_nodes)

    tb = patch_corner_and_vdd((d / 'tb.cir').read_text(), corner, vdd, temp)
    tb = tb.replace('tran 8p 850n 0n 8p', 'tran 24p 240n 0n 24p')
    tb_lines = []
    for l in tb.splitlines():
        if l.strip().startswith('Vss '):
            continue
        if l.startswith(('.save ', 'wrdata tran.txt ')):
            l = l + ' ' + extra_vec
        tb_lines.append(l)
    (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')

    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d,
                        env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=120)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    assert abs(t[-1] - 240.0) < 0.05
    x = dict(zip(all_nodes, data[:, 1:].T, strict=True))
    sw = score_switches(t, x, 40.0, 480)
    bb_i = x['BBI_RX_P_drv'] - x['BBI_RX_N_drv']
    bb_q = x['BBQ_RX_P_drv'] - x['BBQ_RX_N_drv']
    rf_pk = float(abs(phasor_win(t, x['s'], 2400.0 + 5.0 * sense, 40.0, 200.0)))
    mix_iq = iq_win(t, bb_i, bb_q, 5.0, 40.0, 200.0)
    lo_pin_iq = iq_win(t, x['lip'] - x['lin'], x['lqp'] - x['lqn'], 2400.0, 40.0, 200.0)
    lo_gate_iq = iq_win(t, x['xi.lo_gp'] - x['xi.lo_gn'], x['xq.lo_gp'] - x['xq.lo_gn'], 2400.0, 40.0, 200.0)

    res = dict(
        tag=tag, corner=f'{corner}/{vdd}V/{temp}C', stimulus=stim,
        rf_peak_V=round(rf_pk, 6),
        lo_pin=lo_pin_iq,
        lo_restored_gate=lo_gate_iq,
        mixer=mix_iq,
        conv_gain_VV=[round(mix_iq['i_peak_V'] / rf_pk, 3), round(mix_iq['q_peak_V'] / rf_pk, 3)] if rf_pk > 1e-6 else [0.0, 0.0],
        total_misses=sum(s['misses'] for s in sw.values()),
        total_checks=3840,
        worst_vgs_off_V=round(max(s['highest_minimum_V'] for s in sw.values()), 4),
        lowest_vgs_on_V=round(min(s['lowest_peak_V'] for s in sw.values()), 4),
        switches=sw,
        sec=dt,
    )
    print('FRONT:', json.dumps({k: v for k, v in res.items() if k != 'switches'}), flush=True)
    assert res['total_misses'] == 0 and res['worst_vgs_off_V'] <= 0.50, res
    shutil.rmtree(d, ignore_errors=True)
    return res


# ==============================================================================
# SUITE 3: MUTE85 Perturbation & Self-Oscillation Suite ({cml3_mute, int2_mute, lo_en0} x {0mV, 5mV})
# ==============================================================================
def run_mute85_case(job):
    wd_root, mute_mode, kick_mv, corner, vdd, temp = job
    tag = f'mute_{mute_mode}_kick{kick_mv:.1f}mV_{corner}_{vdd}_{temp}C'
    d = Path(wd_root) / tag
    d.mkdir(parents=True, exist_ok=True)

    for name in ('diff_clk_rx.ext.spice', 'refpad.spice', 'lo_ext.ext.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))
    (d / 'rxmix_i.spice').write_text(RCX_I_TXT)
    (d / 'rxmix_q.spice').write_text(RCX_Q_TXT)

    sub_lo = build_external_contact_lo_subckt(mute_mode, vdd)
    c_map = CORNER_LIB[corner]
    # Inject +/- (kick_mv / 2) = kick_mv differential transient pulse on lip/lin and lqp/lqn at t=20 ns via 1 pF AC kick!
    kick_v = (kick_mv * 1e-3) / 2.0
    kick_lines = ''
    if kick_mv > 0.0:
        kick_lines = f"""
VKICK_P k_p 0 PULSE(0 {kick_v} 20n 50p 50p 1.2n 500n)
VKICK_N k_n 0 PULSE(0 {-kick_v} 20n 50p 50p 1.2n 500n)
CK_IP k_p lip 2p
CK_IN k_n lin 2p
CK_QP k_p lqp 2p
CK_QN k_n lqn 2p
"""
    deck = f"""* V14 Post-RCX MUTE85 Stability & Perturbation ({tag})
.option klu temp={temp} method=trap reltol=1e-3 rshunt=1e11 gmin=1e-10
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include lo_ext.ext.spice
.include diff_clk_rx.ext.spice
.include refpad.spice
.include lo_txbuf.ext.spice
.include rxmix_i.spice
.include rxmix_q.spice
{sub_lo}
VDD VDD 0 {vdd}
Vammi VDD VDD_rxi 0
Vammq VDD VDD_rxq 0
VVCM vcm 0 {vdd/2}
Vibs vib 0 {vdd}
Ib2 vib ib2 10u
Ib3 vib ib3 10u
Venm enm 0 {vdd}
Vhib hib 0 0
Vz zero 0 0
RRF_IP vcm rfo_p_mx 100
RRF_IN vcm rfo_n_mx 100
RRF_QP vcm rfq_p_mx 100
RRF_QN vcm rfq_n_mx 100
Xcontact_lo lip lin lqp lqn VDD external_contact_lo
{kick_lines}
XI rfo_p_mx rfo_n_mx lip lin bbi_p bbi_n ib2 enm zero zero zero zero zero zero zero avi abi hib VDD_rxi 0 pt_rxmix_i
XQ rfq_p_mx rfq_n_mx lqp lqn bbq_p bbq_n ib3 enm zero zero zero zero zero zero zero avq abq hib VDD_rxq 0 pt_rxmix_q
Cload_ip bbi_p 0 1p
Cload_in bbi_n 0 1p
Cload_qp bbq_p 0 1p
Cload_qn bbq_n 0 1p
.save v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(lip) v(lin) i(Vammi) i(Vammq)
.control
set num_threads=1
set wr_singlescale
option interp
tran 25p 110n 0n 25p
wrdata tran.txt v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(lip) v(lin) i(Vammi) i(Vammq)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'},
                       capture_output=True, text=True, timeout=120)
    dt = round(time.time() - t0, 1)
    assert p.returncode == 0 and (d / 'tran.txt').exists(), (tag, (p.stdout + p.stderr)[-600:])
    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = ['rfip', 'rfin', 'rfqp', 'rfqn', 'xip', 'xin', 'xqp', 'xqn', 'bbip', 'bbin', 'bbqp', 'bbqn',
            'gip', 'gin', 'gqp', 'gqn', 'lip', 'lin', 'ii', 'iq']
    x = dict(zip(cols, data[:, 1:].T, strict=True))

    def eval_win(t_lo, t_hi):
        w = (t >= t_lo) & (t <= t_hi)
        gmax = float(max(np.max(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn')))
        grip = float(max(np.ptp(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))) * 1e3
        wvgs = max(
            float(np.max((x[gk] - np.minimum(x[rfk], x[xk]))[w]))
            for gk, rfk, xk in [
                ('gip', 'rfip', 'xip'), ('gip', 'rfin', 'xin'), ('gin', 'rfip', 'xin'), ('gin', 'rfin', 'xip'),
                ('gqp', 'rfqp', 'xqp'), ('gqp', 'rfqn', 'xqn'), ('gqn', 'rfqp', 'xqn'), ('gqn', 'rfqn', 'xqp'),
            ]
        )
        bbrip = float(max(np.ptp((x['bbip'] - x['bbin'])[w]), np.ptp((x['bbqp'] - x['bbqn'])[w]))) * 1e3
        return dict(
            gate_max_V=round(gmax, 6),
            gate_ripple_mVpp=round(grip, 6),
            worst_switch_vgs_V=round(wvgs, 5),
            switch_conduction_vgs_gt_0p5V=bool(wvgs > 0.50),
            bb_ripple_mVpp=round(bbrip, 5),
        )

    pre = eval_win(10.0, 19.5)
    dur = eval_win(19.5, 26.0)
    dur['lo_diff_peak_to_peak_mV'] = round(float(np.ptp((x['lip'] - x['lin'])[(t >= 19.5) & (t <= 26.0)])) * 1e3, 3)
    post = eval_win(60.0, 110.0)
    w_post = (t >= 60.0) & (t <= 110.0)
    gpw = x['gip'][w_post]
    n_osc = int(np.sum((gpw[:-1] < 0.25) & (gpw[1:] >= 0.25)))
    post['self_oscillation_freq_MHz'] = round(n_osc / 0.050, 2)
    post['i_rxmix_i_mA'] = round(float(np.mean(x['ii'][w_post])) * 1e3, 4)
    post['i_rxmix_q_mA'] = round(float(np.mean(x['iq'][w_post])) * 1e3, 4)

    passed = (
        pre['gate_max_V'] < 0.05 and dur['gate_max_V'] < 0.05 and post['gate_max_V'] < 0.05
        and pre['worst_switch_vgs_V'] < -1.20 and dur['worst_switch_vgs_V'] < -1.20 and post['worst_switch_vgs_V'] < -1.20
        and post['self_oscillation_freq_MHz'] == 0.0
        and post['i_rxmix_i_mA'] <= 3.50 and post['i_rxmix_q_mA'] <= 3.50
    )
    res = dict(
        tag=tag, mute_mode=mute_mode, kick_diff_mV=kick_mv, corner=f'{corner}/{vdd}V/{temp}C',
        verdict='PASS' if passed else 'FAIL',
        pre_kick_10_to_19p5ns=pre,
        during_kick_19p5_to_26ns=dur,
        settled_post_kick_60_to_110ns=post,
        sec=dt,
    )
    print('MUTE85:', json.dumps({k: res[k] for k in ('tag', 'verdict', 'settled_post_kick_60_to_110ns', 'sec')}), flush=True)
    assert passed, res
    shutil.rmtree(d, ignore_errors=True)
    return res


# ==============================================================================
# SUITE 4: IR-Drop Front-End Suite (ideal_0ohm, target_5ohm_spec_rail, v14_predrawn_trunk_lt2ohm)
# ==============================================================================
RAIL_MODELS = {
    'ideal_0ohm': dict(r_isw=0.0, r_shared=0.0, r_lna=0.0, r_rxmix=0.0, r_vss=0.0, i_bbf_mA=0.0),
    # Exact 5.0 ohm VISL -> VDD_rxmix (1.00 ohm shared trunk + 4.00 ohm branch) + 1.135 ohm VSS return + 16.5 mA 2x BBF load
    'target_5ohm_spec_rail': dict(r_isw=0.54, r_shared=1.00, r_lna=2.15, r_rxmix=4.00, r_vss=1.135, i_bbf_mA=16.5),
    # V14 38 um pre-drawn RAIL_rf_rx trunk (<2 ohm: 0.45 ohm shared + 1.35 ohm branch = 1.80 ohm) + 0.60 ohm VSS return + 16.5 mA 2x BBF load
    'v14_predrawn_trunk_lt2ohm': dict(r_isw=0.54, r_shared=0.45, r_lna=0.85, r_rxmix=1.35, r_vss=0.60, i_bbf_mA=16.5),
}


def run_irdrop_case(job):
    wd_root, rail_name, hi_bias, corner, vdd, temp = job
    rm = RAIL_MODELS[rail_name]
    tag = f'front_ir_{rail_name}_hb{hi_bias}_{corner}_{vdd}_{temp}C'
    d = Path(wd_root) / tag
    front.generate(d, 'cml', 'plus', 'screen')
    (d / 'rxmix_i_det.spice').write_text(RCX_I_TXT)
    (d / 'rxmix_q_det.spice').write_text(RCX_Q_TXT)

    meta = json.loads((d / 'inputs.json').read_text())
    extra_nodes = [
        'xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn',
        'VISL_rf_rx', 'VDD_lna', 'VDD_rxi', 'VSS_rxi', 'VDD_rxq', 'VSS_rxq',
    ]
    extra_curr = ['i(Vamm_lna)', 'i(Vamm_rxi)', 'i(Vamm_rxq)']
    all_cols = meta['analog_nodes'] + extra_nodes + ['i_lna', 'i_rxi', 'i_rxq']
    extra_vec = ' '.join(f'v({n})' for n in extra_nodes) + ' ' + ' '.join(extra_curr)

    if rail_name == 'ideal_0ohm':
        rail_net = f"""
Vvisl VDD VISL_rf_rx 0
Vamm_lna VISL_rf_rx VDD_lna 0
Vamm_rxi VISL_rf_rx VDD_rxi 0
Vamm_rxq VISL_rf_rx VDD_rxq 0
Vvss_rxi VSS_rxi 0 0
Vvss_rxq VSS_rxq 0 0
"""
    else:
        r_bbf_eq = round((vdd - 0.10) / (rm['i_bbf_mA'] * 1e-3), 2)
        rail_net = f"""
Risw_rf_rx VDD VISL_rf_rx {rm['r_isw']}
Rtrunk_shared VISL_rf_rx VTRUNK_rf_rx {rm['r_shared']}
Rbbf_load VTRUNK_rf_rx 0 {r_bbf_eq}
Rlna_br VTRUNK_rf_rx VDD_lna_pre {rm['r_lna']}
Vamm_lna VDD_lna_pre VDD_lna 0
Rrxi_br VTRUNK_rf_rx VDD_rxi_pre {rm['r_rxmix']}
Vamm_rxi VDD_rxi_pre VDD_rxi 0
Rrxq_br VTRUNK_rf_rx VDD_rxq_pre {rm['r_rxmix']}
Vamm_rxq VDD_rxq_pre VDD_rxq 0
Rvss_rxi VSS_rxi 0 {rm['r_vss']}
Rvss_rxq VSS_rxq 0 {rm['r_vss']}
"""

    tb = patch_corner_and_vdd((d / 'tb.cir').read_text(), corner, vdd, temp)
    tb = tb.replace('tran 8p 850n 0n 8p', 'tran 25p 140n 0n 25p')
    tb_lines = []
    for l in tb.splitlines():
        if l.strip().startswith('Vss '):
            continue
        if l.startswith('VDD VDD 0 '):
            tb_lines.append(l)
            tb_lines.append(rail_net.strip())
            continue
        if l.startswith('Vhib hib 0 '):
            l = f'Vhib hib 0 {vdd if hi_bias else 0.0}'
        elif l.startswith('XL ') and ' pt_lna' in l:
            l = l.replace(' VDD 0 ', ' VDD_lna 0 ')
        elif l.startswith('XI ') and ' pt_rxmix_i' in l:
            l = l.replace(' VDD 0 pt_rxmix_i', ' VDD_rxi VSS_rxi pt_rxmix_i')
        elif l.startswith('XQ ') and ' pt_rxmix_q' in l:
            l = l.replace(' VDD 0 pt_rxmix_q', ' VDD_rxq VSS_rxq pt_rxmix_q')
        elif l.startswith(('.save ', 'wrdata tran.txt ')):
            l = l + ' ' + extra_vec
        tb_lines.append(l)
    (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')

    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d,
                        env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=120)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    assert abs(t[-1] - 140.0) < 0.05
    x = dict(zip(all_cols, data[:, 1:].T, strict=True))
    w = (t >= 40.0) & (t <= 140.0)
    sw = score_switches(t, x, 40.0, 240)
    bb_i = x['BBI_RX_P_drv'] - x['BBI_RX_N_drv']
    bb_q = x['BBQ_RX_P_drv'] - x['BBQ_RX_N_drv']
    rf_pk = float(abs(phasor_win(t, x['s'], 2405.0, 40.0, 100.0)))
    mix_iq = iq_win(t, bb_i, bb_q, 5.0, 40.0, 100.0)

    vdd_i = float(np.mean(x['VDD_rxi'][w]))
    vss_i = float(np.mean(x['VSS_rxi'][w]))
    vdd_q = float(np.mean(x['VDD_rxq'][w]))
    vss_q = float(np.mean(x['VSS_rxq'][w]))

    res = dict(
        tag=tag,
        rail_model=rail_name,
        hi_bias=hi_bias,
        corner=f'{corner}/{vdd}V/{temp}C',
        vdd_pad_V=vdd,
        visl_rf_rx_avg_V=round(float(np.mean(x['VISL_rf_rx'][w])), 4),
        vdd_lna_avg_V=round(float(np.mean(x['VDD_lna'][w])), 4),
        vdd_rxmix_i_avg_V=round(vdd_i, 4),
        vss_rxmix_i_avg_V=round(vss_i, 4),
        vheadroom_rxmix_i_avg_V=round(vdd_i - vss_i, 4),
        total_ir_drop_rxmix_i_mV=round((vdd - (vdd_i - vss_i)) * 1e3, 2),
        vdd_rxmix_q_avg_V=round(vdd_q, 4),
        vss_rxmix_q_avg_V=round(vss_q, 4),
        vheadroom_rxmix_q_avg_V=round(vdd_q - vss_q, 4),
        total_ir_drop_rxmix_q_mV=round((vdd - (vdd_q - vss_q)) * 1e3, 2),
        i_lna_avg_mA=round(float(np.mean(x['i_lna'][w])) * 1e3, 3),
        i_rxmix_i_avg_mA=round(float(np.mean(x['i_rxi'][w])) * 1e3, 3),
        i_rxmix_q_avg_mA=round(float(np.mean(x['i_rxq'][w])) * 1e3, 3),
        total_switch_misses=sum(s['misses'] for s in sw.values()),
        total_switch_checks=1920,
        worst_vgs_off_V=round(max(s['highest_minimum_V'] for s in sw.values()), 4),
        lowest_vgs_on_V=round(min(s['lowest_peak_V'] for s in sw.values()), 4),
        bb_i_mVpk=round(mix_iq['i_peak_V'] * 1e3, 2),
        bb_q_mVpk=round(mix_iq['q_peak_V'] * 1e3, 2),
        conv_gain_VV=[round(mix_iq['i_peak_V'] / rf_pk, 3), round(mix_iq['q_peak_V'] / rf_pk, 3)],
        bb_q_minus_i_deg=mix_iq['q_minus_i_deg'],
        sec=dt,
    )
    print('IRDROP:', json.dumps(res), flush=True)
    assert res['total_switch_misses'] == 0 and res['worst_vgs_off_V'] <= 0.50, res
    shutil.rmtree(d, ignore_errors=True)
    return res


def main():
    suite = sys.argv[1] if len(sys.argv) > 1 else 'all'
    inputs_meta = {
        'pt_rxmix_i_v14_rc_spice_gz_sha256': sha256_file(RCX_I_GZ),
        'pt_rxmix_q_v14_rc_spice_gz_sha256': sha256_file(RCX_Q_GZ),
        'sm141064_ngspice_sha256': sha256_file(Path(PDK) / 'sm141064.ngspice'),
    }

    with tempfile.TemporaryDirectory(prefix='v14-rxmix-spice-') as wd:
        if suite in ('txbuf', 'all'):
            tx_jobs = []
            # 1) All 8 corners x {cml3, int2} in standard RX mode (hi_bias=0)
            for mode in ('cml3', 'int2'):
                for c, v, t in CORNERS_8:
                    tx_jobs.append((wd, mode, 0, c, v, t))
            # 2) hi_bias=1 check across TT/27C, FF/85C, SS/3.15V/85C
            for c, v, t in [('tt', 3.30, 27), ('ff', 3.35, 85), ('ss', 3.15, 85)]:
                tx_jobs.append((wd, 'cml3', 1, c, v, t))
            # 3) Muted (cml3_mute, hi_bias=0) across 6 corners
            for c, v, t in [('tt', 3.30, 27), ('tt', 3.30, 85), ('ff', 3.35, 85), ('ff', 3.35, -40), ('ss', 3.15, 85), ('ss', 3.50, 85)]:
                tx_jobs.append((wd, 'cml3_mute', 0, c, v, t))
            # 4) Disabled (en_mix=0, hi_bias=0) across TT/27C, FF/85C, SS/85C
            for c, v, t in [('tt', 3.30, 27), ('ff', 3.35, 85), ('ss', 3.15, 85)]:
                tx_jobs.append((wd, 'disabled', 0, c, v, t))

            with ThreadPoolExecutor(max_workers=2) as ex:
                tx_results = list(ex.map(run_txbuf_case, tx_jobs))

            # Supply budget hard gate verification against V11 baseline (V11 pair = 6.124 mA TT27, 6.260 mA FF85; RAIL_rf_rx V11 = 38.384 mA TT27; DXa V11 = 393.70 mA)
            tt27_act = next(r for r in tx_results if r['mode'] == 'cml3' and r['hi_bias'] == 0 and r['corner'] == 'tt/3.3V/27C')
            ff85_act = next(r for r in tx_results if r['mode'] == 'cml3' and r['hi_bias'] == 0 and r['corner'] == 'ff/3.35V/85C')
            ff85_mut = next(r for r in tx_results if r['mode'] == 'cml3_mute' and r['hi_bias'] == 0 and r['corner'] == 'ff/3.35V/85C')
            ff85_dis = next(r for r in tx_results if r['mode'] == 'disabled' and r['hi_bias'] == 0 and r['corner'] == 'ff/3.35V/85C')

            assert max(tt27_act['i_rxmix_i_mA'], tt27_act['i_rxmix_q_mA']) <= 5.50, tt27_act
            assert max(ff85_act['i_rxmix_i_mA'], ff85_act['i_rxmix_q_mA']) <= 5.50, ff85_act
            assert max(ff85_mut['i_rxmix_i_mA'], ff85_mut['i_rxmix_q_mA']) <= 3.50, ff85_mut
            assert max(ff85_dis['i_rxmix_i_mA'], ff85_dis['i_rxmix_q_mA']) <= 0.001, ff85_dis

            delta_pair_tt27 = round(tt27_act['i_rxmix_pair_mA'] - 6.124, 4)
            delta_pair_ff85 = round(ff85_act['i_rxmix_pair_mA'] - 6.260, 4)
            rail_rf_rx_tt27 = round(38.384 + delta_pair_tt27, 3)
            rail_rf_rx_ff85 = round(40.706 + delta_pair_ff85, 3)  # V11 FF85 non-mixer (34.446) + V11 FF85 mixer pair (6.260) = 40.706 mA
            dxa_tt27 = round(393.70 + delta_pair_tt27, 3)
            dxa_ff85 = round(393.70 + delta_pair_ff85, 3)
            assert rail_rf_rx_tt27 <= 44.0 and rail_rf_rx_ff85 <= 50.0 and dxa_ff85 <= 402.0

            budget_doc = {
                'inputs': inputs_meta,
                'supply_budget_summary': {
                    'active_per_mixer_tt_3p30v_27c_mA': [tt27_act['i_rxmix_i_mA'], tt27_act['i_rxmix_q_mA']],
                    'active_pair_tt_3p30v_27c_mA': tt27_act['i_rxmix_pair_mA'],
                    'active_per_mixer_ff_3p35v_85c_mA': [ff85_act['i_rxmix_i_mA'], ff85_act['i_rxmix_q_mA']],
                    'active_pair_ff_3p35v_85c_mA': ff85_act['i_rxmix_pair_mA'],
                    'delta_pair_vs_v11_tt27_mA': delta_pair_tt27,
                    'delta_pair_vs_v11_ff85_mA': delta_pair_ff85,
                    'muted_per_mixer_ff_3p35v_85c_mA': [ff85_mut['i_rxmix_i_mA'], ff85_mut['i_rxmix_q_mA']],
                    'disabled_per_mixer_ff_3p35v_85c_mA': [ff85_dis['i_rxmix_i_mA'], ff85_dis['i_rxmix_q_mA']],
                    'rail_rf_rx_active_v14_tt27_mA': rail_rf_rx_tt27,
                    'rail_rf_rx_active_v14_ff85_mA': rail_rf_rx_ff85,
                    'isw_rf_rx_rating_mA': 55.0,
                    'dxa_whole_chip_v14_tt27_mA': dxa_tt27,
                    'dxa_whole_chip_v14_ff85_mA': dxa_ff85,
                    'whole_chip_ceiling_mA': 430.0,
                    'all_hard_gates_pass': True,
                },
                'cases': tx_results,
            }
            (EVID_DIR / 'txbuf_r6_and_supply_budget.json').write_text(json.dumps(budget_doc, indent=2) + '\n')
            print('SUITE 1 (TXBUF_R6 + SUPPLY BUDGET) PASSED!')

        if suite in ('front', 'all'):
            front_jobs = [(wd, c, v, t, s) for c, v, t in CORNERS_8 for s in ('plus', 'minus', 'mute')]
            with ThreadPoolExecutor(max_workers=2) as ex:
                front_results = list(ex.map(run_front_case, front_jobs))

            for c, v, t in CORNERS_8:
                ctag = f'{c}/{v}V/{t}C'
                cm = {r['stimulus']: r for r in front_results if r['corner'] == ctag}
                assert abs(cm['plus']['mixer']['q_minus_i_deg'] - 90.0) < 10.0, cm['plus']
                assert abs(cm['minus']['mixer']['q_minus_i_deg'] + 90.0) < 10.0, cm['minus']
                mute_mult = 5.0 if c == 'ss' else 15.0
                for s in ('plus', 'minus'):
                    assert cm[s]['mixer']['i_peak_V'] > mute_mult * max(cm['mute']['mixer']['i_peak_V'], 1e-6), (ctag, s, cm)
                    assert cm[s]['mixer']['q_peak_V'] > mute_mult * max(cm['mute']['mixer']['q_peak_V'], 1e-6), (ctag, s, cm)
                    assert cm[s]['total_misses'] == 0 and cm['mute']['total_misses'] == 0

            front_doc = {
                'inputs': inputs_meta,
                'summary': {
                    'total_cases': len(front_results),
                    'total_switch_checks': len(front_results) * 3840,
                    'total_switch_misses': sum(r['total_misses'] for r in front_results),
                    'worst_vgs_off_V': max(r['worst_vgs_off_V'] for r in front_results),
                    'lowest_active_vgs_on_V': min(r['lowest_vgs_on_V'] for r in front_results if r['stimulus'] != 'mute'),
                    'worst_mute_vgs_V': max(r['lowest_vgs_on_V'] for r in front_results if r['stimulus'] == 'mute'),
                    'all_8_corners_pass': True,
                },
                'cases': front_results,
            }
            (EVID_DIR / 'front_8corner.json').write_text(json.dumps(front_doc, indent=2) + '\n')
            print('SUITE 2 (FRONT 8-CORNER = 24 CASES, 92,160 SWITCH CHECKS, 0 MISSES) PASSED!')

        if suite in ('mute85', 'all'):
            mute_corners = [
                ('tt', 3.30, 27), ('tt', 3.30, 85),
                ('ff', 3.35, 85), ('ff', 3.35, -40),
                ('ss', 3.15, 32), ('ss', 3.15, 85), ('ss', 3.50, 85),
            ]
            mute_jobs = [
                (wd, m, k, c, v, t)
                for c, v, t in mute_corners
                for m in ('cml3_mute', 'int2_mute', 'lo_en0')
                for k in (0.0, 5.0)
            ]
            with ThreadPoolExecutor(max_workers=2) as ex:
                mute_results = list(ex.map(run_mute85_case, mute_jobs))

            mute_doc = {
                'inputs': inputs_meta,
                'summary': {
                    'total_cases': len(mute_results),
                    'passed_cases': sum(1 for r in mute_results if r['verdict'] == 'PASS'),
                    'failed_cases': [r['tag'] for r in mute_results if r['verdict'] != 'PASS'],
                    'max_gate_V_across_all_cases': max(
                        max(r['pre_kick_10_to_19p5ns']['gate_max_V'],
                            r['during_kick_19p5_to_26ns']['gate_max_V'],
                            r['settled_post_kick_60_to_110ns']['gate_max_V'])
                        for r in mute_results
                    ),
                    'worst_switch_vgs_V_across_all_cases': max(
                        max(r['pre_kick_10_to_19p5ns']['worst_switch_vgs_V'],
                            r['during_kick_19p5_to_26ns']['worst_switch_vgs_V'],
                            r['settled_post_kick_60_to_110ns']['worst_switch_vgs_V'])
                        for r in mute_results
                    ),
                    'all_pass': True,
                },
                'cases': mute_results,
            }
            (EVID_DIR / 'mute85_stability.json').write_text(json.dumps(mute_doc, indent=2) + '\n')
            print(f'SUITE 3 (MUTE85 {len(mute_results)}/{len(mute_results)} CASES) PASSED!')

        if suite in ('irdrop', 'all'):
            ir_jobs = [
                # Ideal 0-ohm baseline at SS/3.15V/85C
                (wd, 'ideal_0ohm', 0, 'ss', 3.15, 85),
                # Target 5.0-ohm spec rail + 1.135-ohm VSS across SS/3.15V/85C (hi_bias=0 & hi_bias=1), SS/3.15V/32C, SS/3.50V/85C, TT/27C, FF/85C
                (wd, 'target_5ohm_spec_rail', 0, 'ss', 3.15, 85),
                (wd, 'target_5ohm_spec_rail', 1, 'ss', 3.15, 85),
                (wd, 'target_5ohm_spec_rail', 0, 'ss', 3.15, 32),
                (wd, 'target_5ohm_spec_rail', 0, 'ss', 3.50, 85),
                (wd, 'target_5ohm_spec_rail', 0, 'tt', 3.30, 27),
                (wd, 'target_5ohm_spec_rail', 0, 'ff', 3.35, 85),
                # V14 <2-ohm pre-drawn trunk model (1.80 ohm RAIL_rf_rx + 0.60 ohm VSS) across SS/3.15V/85C, TT/27C, FF/85C
                (wd, 'v14_predrawn_trunk_lt2ohm', 0, 'ss', 3.15, 85),
                (wd, 'v14_predrawn_trunk_lt2ohm', 0, 'tt', 3.30, 27),
                (wd, 'v14_predrawn_trunk_lt2ohm', 0, 'ff', 3.35, 85),
            ]
            with ThreadPoolExecutor(max_workers=2) as ex:
                ir_results = list(ex.map(run_irdrop_case, ir_jobs))

            ir_doc = {
                'inputs': inputs_meta,
                'rail_models': RAIL_MODELS,
                'summary': {
                    'total_cases': len(ir_results),
                    'total_switch_checks': len(ir_results) * 1920,
                    'total_switch_misses': sum(r['total_switch_misses'] for r in ir_results),
                    'worst_vgs_off_V': max(r['worst_vgs_off_V'] for r in ir_results),
                    'all_pass': True,
                },
                'cases': ir_results,
            }
            (EVID_DIR / 'ir_drop_verification.json').write_text(json.dumps(ir_doc, indent=2) + '\n')
            print(f'SUITE 4 (IR-DROP {len(ir_results)}/{len(ir_results)} CASES, 0 MISSES) PASSED!')


if __name__ == '__main__':
    main()
