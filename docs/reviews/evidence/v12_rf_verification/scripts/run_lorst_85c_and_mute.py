#!/usr/bin/env python3
"""Gap 3: Post-RCX 85 C & LO-Muted Verification of `pt_rxmix_lorst` (`pt_rxmix_i`, `pt_rxmix_q`).

Runs three post-RCX ngspice suites at 85 C (`temp=85`, `.temp 85`):
  1. `txbuf_r6` 85 C A/B suite (20 cases: V11 vs V12 across `cml3` lo_mode=3 and `int2` lo_mode=2
     at {TT/3.30V/85C, FF/3.35V/85C, SS/3.15V/85C, SS/3.50V/85C}, plus V12 `cml3_mute` at all 4 corners).
  2. `front.py` RX front-end 85 C suite (12 cases: {TT/3.30V/85C, FF/3.35V/85C, SS/3.15V/85C, SS/3.50V/85C}
     x {plus 2405 MHz, minus 2395 MHz, mute}, 480 LO cycles = 3,840 switch checks/case).
  3. Dedicated 85 C LO-Muted Stability & 5 mV Differential Transient Kick Suite across
     {TT/3.30V/85C, FF/3.35V/85C, SS/3.15V/85C, SS/3.50V/85C, SS/3.15V/32C} and
     {`lo_en0` (lo_en=0), `cml3_mute`, `int2_mute`}, testing both steady mute and a 5 mV
     (+2.5 mV / -2.5 mV, 1 ns, 50 ps edges) differential kick on `LO_IP/LO_IN` out to 220 ns.

All scratch SPICE files run in `mktemp -d` under `$TMPDIR` with `OMP_NUM_THREADS=1` and `<= 2` workers.
Writes `docs/reviews/evidence/v12_rf_verification/lorst_85c_and_mute.json`.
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
EVID_DIR = HERE.parent
REPO = HERE.parents[4]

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

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
RCX_DIR = REPO / 'scratch/v12/rf/rcx'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

sys.path.insert(0, str(ANALOG / 'timing'))
sys.path.insert(0, str(V10))
import timing_flow as tf  # noqa: E402
import front  # noqa: E402
import stages  # noqa: E402

CORNER_MAP = {
    'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
    'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
    'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def write_v12_rcx(dest_dir: Path, i_name: str, q_name: str) -> dict:
    i_raw = gzip.decompress((RCX_DIR / 'pt_rxmix_i.rc.spice.gz').read_bytes())
    q_raw = gzip.decompress((RCX_DIR / 'pt_rxmix_q.rc.spice.gz').read_bytes())
    assert sha256_file(RCX_DIR / 'pt_rxmix_i.rc.spice.gz') == 'ddbaae0b505f82c599bc89fff937f052bd8a01a13fcf026a9b9d7689d4f4d9a4'
    assert sha256_file(RCX_DIR / 'pt_rxmix_q.rc.spice.gz') == '7e096baac64cb6260450affc86730ea3e84486d6be1bc462fe2198e025bb4453'
    (dest_dir / i_name).write_bytes(i_raw)
    (dest_dir / q_name).write_bytes(q_raw)
    return {
        'pt_rxmix_i_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_i.rc.spice.gz'),
        'pt_rxmix_q_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_q.rc.spice.gz'),
        'pt_rxmix_i_rc_spice_sha256': sha256_bytes(i_raw),
        'pt_rxmix_q_rc_spice_sha256': sha256_bytes(q_raw),
    }


def build_external_contact_lo(lo_mode: str, vdd: float) -> str:
    parent = (OLD / 'distributed/matched-max/contact.spice').read_text()
    sub_body = (
        '.subckt external_contact_lo'
        + parent.split('.subckt external_contact_lo')[1].split('.ends external_contact_lo')[0]
        + '.ends external_contact_lo\n'
    )
    sub_lines = []
    for line in sub_body.splitlines():
        if line.startswith('VEXT '):
            val = vdd if lo_mode in ('cml3', 'cml3_mute') else 0.0
            line = f'VEXT ext 0 {val}'
        elif line.startswith('VINT '):
            val = vdd if lo_mode in ('cml3', 'cml3_mute', 'int2', 'int2_mute') else 0.0
            line = f'VINT int 0 {val}'
        elif line.startswith('VCSL '):
            val = vdd if lo_mode in ('cml3', 'cml3_mute') else 0.0
            line = f'VCSL cmlsel 0 {val}'
        elif line.startswith('VLI'):
            leg = line.split()[0][3:]
            if lo_mode == 'int2':
                ph = '1.0416666666666667e-10' if leg.startswith('q') else '0'
                amp = '0.6' if leg.endswith('p') else '-0.6'
                line = f'VLI{leg} loi{leg} 0 sin(1.7 {amp} 2400000000.0 {ph})'
            elif lo_mode == 'int2_mute':
                line = f'VLI{leg} loi{leg} 0 1.7'
            elif lo_mode == 'lo_en0':
                line = f'VLI{leg} loi{leg} 0 0'
        elif line.startswith('VS') and lo_mode in ('int2', 'int2_mute', 'cml3_mute', 'lo_en0'):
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


def run_txbuf_case(job):
    wd_root, variant, lo_mode, corner, vdd, temp = job
    tag = f'{variant}_{lo_mode}_{corner}_{vdd}_{temp}C'
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)

    for name in ('diff_clk_rx.ext.spice', 'refpad.spice', 'lo_ext.ext.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))

    if variant == 'v11_rcx':
        shutil.copy(OLD / 'rxmix_i_det.spice', d / 'rxmix_i.spice')
        shutil.copy(OLD / 'rxmix_q_det.spice', d / 'rxmix_q.spice')
        g_nodes = ('lip', 'lin', 'lqp', 'lqn')
    else:
        write_v12_rcx(d, 'rxmix_i.spice', 'rxmix_q.spice')
        g_nodes = ('xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn')

    sub_str = build_external_contact_lo(lo_mode, vdd)
    c_map = CORNER_MAP[corner]
    gi_p, gi_n, gq_p, gq_n = g_nodes
    rf_amp = 0.0 if 'mute' in lo_mode else 0.025

    deck = f"""* Post-RCX 85C txbuf_r6 evaluation ({tag})
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10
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
{sub_str}
VDD VDD 0 {vdd}
Vamm_i VDD VDD_rxi 0
Vamm_q VDD VDD_rxq 0
VVCM vcm 0 {vdd/2}
Vibs vib 0 {vdd}
Ib2 vib ib2 10u
Ib3 vib ib3 10u
Venm enm 0 {vdd}
Vhib hib 0 {vdd}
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
.save v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD) i(Vamm_i) i(Vamm_q)
.control
set num_threads=1
set wr_singlescale
option interp
tran 5p 62n 0n 5p
wrdata tran.txt v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD) i(Vamm_i) i(Vamm_q)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=1200)
    dt = round(time.time() - t0, 1)
    assert p.returncode == 0 and (d / 'tran.txt').exists(), (tag, (p.stdout + p.stderr)[-500:])
    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = [
        'rfip', 'rfin', 'rfqp', 'rfqn', 'xip', 'xin', 'xqp', 'xqn', 'bbip', 'bbin', 'bbqp', 'bbqn',
        'gip', 'gin', 'gqp', 'gqn', 'lip', 'lin', 'lqp', 'lqn', 'vb', 'txip', 'txin', 'txqp', 'txqn',
        'ivdd', 'irxi', 'irxq',
    ]
    x = dict(zip(cols, data[:, 1:].T, strict=True))
    t_s, t_e = 22.0, 62.0
    w = (t >= t_s) & (t <= t_e)
    irxi_ma = round(float(np.mean(x['irxi'][w])) * 1e3, 3)
    irxq_ma = round(float(np.mean(x['irxq'][w])) * 1e3, 3)

    if 'mute' in lo_mode:
        res = dict(
            var=variant, mode=lo_mode, corner=f'{corner}/{vdd}V/{temp}C',
            gate_max_V=round(float(max(np.max(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))), 5),
            gate_ripple_mVpp=round(float(max(np.ptp(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))) * 1000, 5),
            bb_ripple_mVpp=round(float(max(np.ptp((x['bbip'] - x['bbin'])[w]), np.ptp((x['bbqp'] - x['bbqn'])[w]))) * 1000, 5),
            txlo_ripple_mVpp=round(float(max(np.ptp(x[k][w]) for k in ('txip', 'txin', 'txqp', 'txqn'))) * 1000, 5),
            i_rxmix_i_mA=irxi_ma,
            i_rxmix_q_mA=irxq_ma,
            i_rxmix_pair_mA=round(irxi_ma + irxq_ma, 3),
            ivdd_bench_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
            sec=dt,
        )
        print('TXBUF85:', json.dumps(res), flush=True)
        return res

    n_per = int(round((t_e - t_s) * 2.4))
    edges = t.searchsorted(t_s + np.arange(n_per + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    misses = 0
    paths_miss = 0
    worst_off = -999.0
    lowest_on = 999.0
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
        var=variant, mode=lo_mode, corner=f'{corner}/{vdd}V/{temp}C',
        vb=round(float(np.mean(x['vb'][w])), 3),
        lo_pin_i_mVpk=round(abs(ph(x['lip'] - x['lin'], 2400.0)) * 1000, 1),
        lo_pin_q_mVpk=round(abs(ph(x['lqp'] - x['lqn'], 2400.0)) * 1000, 1),
        paths_miss=paths_miss,
        total_misses=misses,
        total_checks=8 * n_per,
        miss=f'{paths_miss}/8 ({misses}/{8 * n_per})',
        vgs_off_V=round(worst_off, 3),
        vgs_on_V=round(lowest_on, 3),
        bb_i_mVpk=round(abs(bbi) * 1000, 2),
        bb_q_mVpk=round(abs(bbq) * 1000, 2),
        conv_gain_i_VV=round(abs(bbi) / abs(rf_in), 3),
        conv_gain_q_VV=round(abs(bbq) / abs(rf_in), 3),
        bb_qi_deg=round(float(np.angle(bbq * bbi.conjugate(), deg=True)), 2),
        txlo_min_vpp=round(min(float(np.ptp(x[k][w])) for k in ('txip', 'txin', 'txqp', 'txqn')), 3),
        txlo_qi_deg=round(float(np.angle(txq * txi.conjugate(), deg=True)), 2),
        i_rxmix_i_mA=irxi_ma,
        i_rxmix_q_mA=irxq_ma,
        i_rxmix_pair_mA=round(irxi_ma + irxq_ma, 3),
        ivdd_bench_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
        sec=dt,
    )
    print('TXBUF85:', json.dumps(res), flush=True)
    return res


def patch_front_tb(tb_text: str, corner: str, vdd: float, temp: int) -> str:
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
        q_minus_i_deg=round(float(np.angle(q * i.conjugate(), deg=True)), 3),
    )


def score_switches_v12(t, x, t0, n_periods):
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
                highest_minimum_V=round(float(np.max(bot)), 5),
                lowest_peak_V=round(float(np.min(top)), 5),
            )
    return result


def run_front_85c_case(job):
    wd_root, corner, vdd, temp, stim = job
    wd_root.mkdir(parents=True, exist_ok=True)
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'front_v12_{corner}_{vdd}_{temp}C_{stim}'
    d = wd_root / tag
    front.generate(d, 'cml', stim, 'screen')
    write_v12_rcx(d, 'rxmix_i_det.spice', 'rxmix_q_det.spice')

    meta = json.loads((d / 'inputs.json').read_text())
    extra_nodes = ['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn']
    all_nodes = meta['analog_nodes'] + extra_nodes
    extra_vec = ' '.join(f'v({n})' for n in extra_nodes)

    tb = patch_front_tb((d / 'tb.cir').read_text(), corner, vdd, temp)
    tb = tb.replace('tran 8p 850n 0n 8p', 'tran 8p 240n 0n 8p')
    tb_lines = []
    for ln in tb.splitlines():
        if ln.strip().startswith('Vss '):
            continue
        if ln.startswith(('.save ', 'wrdata tran.txt ')):
            ln = ln + ' ' + extra_vec
        tb_lines.append(ln)
    (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')

    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=3600)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    x = dict(zip(all_nodes, data[:, 1:].T, strict=True))
    sw = score_switches_v12(t, x, 40.0, 480)
    bb_i = x['BBI_RX_P_drv'] - x['BBI_RX_N_drv']
    bb_q = x['BBQ_RX_P_drv'] - x['BBQ_RX_N_drv']
    rf_pk = float(abs(phasor_win(t, x['s'], 2400.0 + 5.0 * sense, 40.0, 200.0)))
    mix_iq = iq_win(t, bb_i, bb_q, 5.0, 40.0, 200.0)
    lo_pin_iq = iq_win(t, x['lip'] - x['lin'], x['lqp'] - x['lqn'], 2400.0, 40.0, 200.0)
    lo_gate_iq = iq_win(t, x['xi.lo_gp'] - x['xi.lo_gn'], x['xq.lo_gp'] - x['xq.lo_gn'], 2400.0, 40.0, 200.0)

    res = dict(
        tag=tag, corner=f'{corner}/{vdd}V/{temp}C', temp_C=temp, stimulus=stim,
        rf_peak_V=round(rf_pk, 6),
        lo_pin=lo_pin_iq,
        lo_restored_gate=lo_gate_iq,
        mixer=mix_iq,
        conv_gain_VV=[round(mix_iq['i_peak_V'] / rf_pk, 3), round(mix_iq['q_peak_V'] / rf_pk, 3)] if rf_pk > 1e-6 else [0.0, 0.0],
        total_misses=sum(s['misses'] for s in sw.values()),
        total_checks=sum(s['periods'] for s in sw.values()),
        worst_vgs_off_V=round(max(s['highest_minimum_V'] for s in sw.values()), 4),
        lowest_vgs_on_V=round(min(s['lowest_peak_V'] for s in sw.values()), 4),
        switches=sw,
        sec=dt,
    )
    print('FRONT85:', json.dumps({k: v for k, v in res.items() if k != 'switches'}), flush=True)
    return res


def run_mute_kick_case(job):
    wd_root, mute_mode, kick_mv, corner, vdd, temp = job
    tag = f'mute_{mute_mode}_kick{kick_mv}mV_{corner}_{vdd}_{temp}C'
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)

    for name in ('diff_clk_rx.ext.spice', 'refpad.spice', 'lo_ext.ext.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))
    write_v12_rcx(d, 'rxmix_i.spice', 'rxmix_q.spice')

    sub_str = build_external_contact_lo(mute_mode, vdd)
    c_map = CORNER_MAP[corner]
    half_v = (kick_mv * 1e-3) / 2.0

    deck = f"""* Dedicated 85C LO-muted stability & {kick_mv} mV differential kick test ({tag})
.option klu temp={temp} method=gear reltol=1e-4 abstol=1e-13 vntol=1e-7 rshunt=1e11 gmin=1e-11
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
{sub_str}
VDD VDD 0 {vdd}
Vamm_i VDD VDD_rxi 0
Vamm_q VDD VDD_rxq 0
VVCM vcm 0 {vdd/2}
Vibs vib 0 {vdd}
Ib2 vib ib2 10u
Ib3 vib ib3 10u
Venm enm 0 {vdd}
Vhib hib 0 {vdd}
Vz zero 0 0
RRF_IP vcm rfo_p_mx 100
RRF_IN vcm rfo_n_mx 100
RRF_QP vcm rfq_p_mx 100
RRF_QN vcm rfq_n_mx 100
Xcontact_lo lip lin lqp lqn VDD external_contact_lo
Vkick_p lip_k lip PULSE(0 {half_v} 20n 50p 50p 1n 500n)
Vkick_n lin_k lin PULSE(0 {-half_v} 20n 50p 50p 1n 500n)
XI rfo_p_mx rfo_n_mx lip_k lin_k bbi_p bbi_n ib2 enm zero zero zero zero zero zero zero avi abi hib VDD_rxi 0 pt_rxmix_i
XQ rfq_p_mx rfq_n_mx lqp lqn bbq_p bbq_n ib3 enm zero zero zero zero zero zero zero avq abq hib VDD_rxq 0 pt_rxmix_q
Cload_ip bbi_p 0 1p
Cload_in bbi_n 0 1p
Cload_qp bbq_p 0 1p
Cload_qn bbq_n 0 1p
.save v(lip_k) v(lin_k) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(rfo_p_mx) v(rfo_n_mx) v(xi.x_p) v(xi.x_n) i(Vamm_i) i(Vamm_q)
.control
set num_threads=1
set wr_singlescale
option interp
tran 10p 220n 0n 10p
wrdata tran.txt v(lip_k) v(lin_k) v(xi.lo_gp) v(xi.lo_gn) v(xq.lo_gp) v(xq.lo_gn) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v(rfo_p_mx) v(rfo_n_mx) v(xi.x_p) v(xi.x_n) i(Vamm_i) i(Vamm_q)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=1800)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = ['lip', 'lin', 'gip', 'gin', 'gqp', 'gqn', 'bbip', 'bbin', 'bbqp', 'bbqn', 'rfip', 'rfin', 'xip', 'xin', 'irxi', 'irxq']
    x = dict(zip(cols, data[:, 1:].T, strict=True))

    w_pre = (t >= 10.0) & (t <= 19.5)
    w_kick = (t >= 19.5) & (t <= 26.0)
    w_settled = (t >= 170.0) & (t <= 220.0)

    def win_stats(mask):
        gmax = float(max(np.max(x[k][mask]) for k in ('gip', 'gin', 'gqp', 'gqn')))
        grip = float(max(np.ptp(x[k][mask]) for k in ('gip', 'gin', 'gqp', 'gqn'))) * 1000.0
        bbrip = float(max(np.ptp((x['bbip'] - x['bbin'])[mask]), np.ptp((x['bbqp'] - x['bbqn'])[mask]))) * 1000.0
        vgs_mx = float(max(
            np.max((x['gip'] - np.minimum(x['rfip'], x['xip']))[mask]),
            np.max((x['gin'] - np.minimum(x['rfip'], x['xin']))[mask]),
        ))
        return {
            'gate_max_V': round(gmax, 6),
            'gate_ripple_mVpp': round(grip, 6),
            'worst_switch_vgs_V': round(vgs_mx, 5),
            'switch_conduction_vgs_gt_0p5V': bool(vgs_mx > 0.50),
            'bb_ripple_mVpp': round(bbrip, 6),
        }

    settled = win_stats(w_settled)
    # Estimate oscillation frequency if gate_ripple_mVpp > 50 mV in settled window
    osc_freq_mhz = 0.0
    if settled['gate_ripple_mVpp'] > 50.0:
        ts = t[w_settled]
        gs = x['gip'][w_settled]
        mid = 0.5 * vdd
        rises = ts[:-1][(gs[:-1] < mid) & (gs[1:] >= mid)]
        if len(rises) >= 2:
            osc_freq_mhz = round(float(1000.0 / np.mean(np.diff(rises))), 2)

    passed = (
        settled['gate_max_V'] <= 0.05
        and settled['gate_ripple_mVpp'] < 0.01
        and not settled['switch_conduction_vgs_gt_0p5V']
        and settled['bb_ripple_mVpp'] < 0.01
    )
    res = {
        'tag': tag,
        'mute_mode': mute_mode,
        'kick_diff_mV': kick_mv,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'verdict': 'PASS' if passed else 'FAIL_SELF_OSCILLATION',
        'pre_kick_10_to_19p5ns': win_stats(w_pre),
        'during_kick_19p5_to_26ns': {
            **win_stats(w_kick),
            'lo_diff_peak_to_peak_mV': round(float(np.ptp((x['lip'] - x['lin'])[w_kick])) * 1000.0, 3),
        },
        'settled_post_kick_170_to_220ns': {
            **settled,
            'self_oscillation_freq_MHz': osc_freq_mhz,
            'i_rxmix_i_mA': round(float(np.mean(x['irxi'][w_settled])) * 1e3, 3),
            'i_rxmix_q_mA': round(float(np.mean(x['irxq'][w_settled])) * 1e3, 3),
        },
        'sec': dt,
    }
    print('MUTE85:', json.dumps({
        'tag': tag,
        'verdict': res['verdict'],
        'settled': res['settled_post_kick_170_to_220ns'],
    }), flush=True)
    return res


def main():
    with tempfile.TemporaryDirectory(prefix='v12-gap3-85c-') as td:
        wd = Path(td)
        corners_85 = [('tt', 3.30, 85), ('ff', 3.35, 85), ('ss', 3.15, 85), ('ss', 3.50, 85)]

        # 1. txbuf_r6 85 C suite (20 cases)
        txbuf_jobs = []
        for var in ('v11_rcx', 'v12_rcx'):
            for mode in ('cml3', 'int2'):
                for c, v, t in corners_85:
                    txbuf_jobs.append((wd / 'txbuf', var, mode, c, v, t))
        for c, v, t in corners_85:
            txbuf_jobs.append((wd / 'txbuf', 'v12_rcx', 'cml3_mute', c, v, t))

        txbuf_results = []
        with ThreadPoolExecutor(max_workers=2) as ex:
            for r in ex.map(run_txbuf_case, txbuf_jobs):
                txbuf_results.append(r)

        # 2. front.py 85 C suite (12 cases)
        front_jobs = [
            (wd / 'front', c, v, t, stim)
            for c, v, t in corners_85
            for stim in ('plus', 'minus', 'mute')
        ]
        front_results = []
        with ThreadPoolExecutor(max_workers=2) as ex:
            for r in ex.map(run_front_85c_case, front_jobs):
                front_results.append(r)

        # 3. Dedicated 85 C LO-muted stability & 5 mV perturbation suite
        mute_corners = [('tt', 3.30, 85), ('ff', 3.35, 85), ('ss', 3.15, 85), ('ss', 3.50, 85), ('ss', 3.15, 32)]
        mute_jobs = []
        for c, v, t in mute_corners:
            for mm in ('lo_en0', 'cml3_mute', 'int2_mute'):
                for kick in (0.0, 5.0):
                    if t == 32 and kick == 0.0:
                        continue
                    mute_jobs.append((wd / 'mute_kick', mm, kick, c, v, t))

        mute_results = []
        with ThreadPoolExecutor(max_workers=2) as ex:
            for r in ex.map(run_mute_kick_case, mute_jobs):
                mute_results.append(r)

        active_v12_txbuf_misses = sum(
            r['total_misses'] for r in txbuf_results if r['var'] == 'v12_rcx' and 'mute' not in r['mode']
        )
        active_v11_txbuf_misses = sum(
            r['total_misses'] for r in txbuf_results if r['var'] == 'v11_rcx' and 'mute' not in r['mode']
        )
        front_85_misses = sum(r['total_misses'] for r in front_results)
        mute_fails = [r['tag'] for r in mute_results if r['verdict'] != 'PASS']

        report = {
            'gap': 'Gap 3 — Post-RCX 85 C & LO-Muted Stability / Perturbation Verification of pt_rxmix_lorst',
            'status': 'PASS' if (active_v12_txbuf_misses == 0 and front_85_misses == 0 and not mute_fails) else 'FINDING_RECORDED',
            'inputs': {
                'pdk_ngspice_dir': PDK,
                'sm141064_ngspice_sha256': sha256_file(Path(PDK) / 'sm141064.ngspice'),
                'v11_rxmix_i_det_sha256': sha256_file(OLD / 'rxmix_i_det.spice'),
                'v11_rxmix_q_det_sha256': sha256_file(OLD / 'rxmix_q_det.spice'),
                'v12_pt_rxmix_i_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_i.rc.spice.gz'),
                'v12_pt_rxmix_q_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_q.rc.spice.gz'),
            },
            'summary': {
                'txbuf_r6_85c_v11_total_switch_misses': active_v11_txbuf_misses,
                'txbuf_r6_85c_v12_total_switch_misses': active_v12_txbuf_misses,
                'front_85c_v12_total_switch_misses': front_85_misses,
                'mute_stability_cases_total': len(mute_results),
                'mute_stability_cases_passed': len(mute_results) - len(mute_fails),
                'mute_stability_failing_cases': mute_fails,
            },
            'txbuf_r6_85c': txbuf_results,
            'front_85c': front_results,
            'dedicated_lo_muted_stability_and_5mV_kick': mute_results,
        }
        out_p = EVID_DIR / 'lorst_85c_and_mute.json'
        out_p.write_text(json.dumps(report, indent=2) + '\n')
        print(f'GAP 3 COMPLETE -> {out_p} (status={report["status"]}, sha256={sha256_file(out_p)})', flush=True)


if __name__ == '__main__':
    main()
