#!/usr/bin/env python3
"""Post-RCX Bench 4C: Compare shipped V11 rxmix_{i,q}_det.spice vs R+C-extracted V12 pt_rxmix_{i,q}.rc.spice
on the exact extracted external_contact_lo (pt_lo_ext + 500-element LO SPEF + pt_lo_txbuf r6 -> pt_txmix)
across lo_mode=2 (internal QVCO) & lo_mode=3 (external LO) and FF/TT/SS (3.15..3.50 V), plus LO-muted stability check."""
import gzip, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[3]
PDK = '/Users/rwalters/pdks/pdk-root/gf180mcuD/libs.tech/ngspice'
NGSPICE = '/Users/rwalters/.local/bin/ngspice'
import os as _os; CERT = Path(_os.environ.get('V12_RF_SCRATCH', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-rf-RZRl9v')) / 'rxmix_v12_cert'
WD = CERT.parent / 'post_rcx_txbuf_r6'
if WD.exists():
    shutil.rmtree(WD)
WD.mkdir(parents=True)

sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/analog/timing'))
import timing_flow as tf

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'


def run_case(job):
    variant, lo_mode, corner, vdd, temp = job
    tag = f'{variant}_{lo_mode}_{corner}_{vdd}'
    d = WD / tag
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
        shutil.copy(CERT / 'pt_rxmix_i.rc.spice', d / 'rxmix_i.spice')
        shutil.copy(CERT / 'pt_rxmix_q.rc.spice', d / 'rxmix_q.spice')
        g_nodes = ('xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn')

    parent = (OLD / 'distributed/matched-max/contact.spice').read_text()
    sub_body = '.subckt external_contact_lo' + parent.split('.subckt external_contact_lo')[1].split('.ends external_contact_lo')[0] + '.ends external_contact_lo\n'
    sub_lines = []
    for line in sub_body.splitlines():
        if line.startswith('VEXT '):
            line = f'VEXT ext 0 {vdd if lo_mode in ("cml3", "cml3_mute") else 0}'
        elif line.startswith('VINT '):
            line = f'VINT int 0 {vdd if lo_mode in ("cml3", "cml3_mute", "int2") else 0}'
        elif line.startswith('VCSL '):
            line = f'VCSL cmlsel 0 {vdd if lo_mode in ("cml3", "cml3_mute") else 0}'
        elif line.startswith('VLI') and lo_mode == 'int2':
            leg = line.split()[0][3:]
            ph = '1.0416666666666667e-10' if leg.startswith('q') else '0'
            amp = '0.6' if leg.endswith('p') else '-0.6'
            line = f'VLI{leg} loi{leg} 0 sin(1.7 {amp} 2400000000.0 {ph})'
        elif line.startswith('VS') and lo_mode in ('int2', 'cml3_mute'):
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

    c_map = {
        'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
        'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
        'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
    }[corner]

    gi_p, gi_n, gq_p, gq_n = g_nodes
    rf_amp = 0.0 if lo_mode == 'cml3_mute' else 0.025
    deck = f"""* Post-RCX LO + pt_rxmix_{{i,q}} + pt_lo_txbuf r6 multi-corner evaluation
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10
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
{chr(10).join(sub_lines)}
VDD VDD 0 {vdd}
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
XI rfo_p_mx rfo_n_mx lip lin bbi_p bbi_n ib2 enm zero zero zero zero zero zero zero avi abi hib VDD 0 pt_rxmix_i
XQ rfq_p_mx rfq_n_mx lqp lqn bbq_p bbq_n ib3 enm zero zero zero zero zero zero zero avq abq hib VDD 0 pt_rxmix_q
Cload_ip bbi_p 0 1p
Cload_in bbi_n 0 1p
Cload_qp bbq_p 0 1p
Cload_qn bbq_n 0 1p
.save v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD)
.control
set num_threads=1
set wr_singlescale
option interp
tran 5p 62n 0n 5p
wrdata tran.txt v(rfo_p_mx) v(rfo_n_mx) v(rfq_p_mx) v(rfq_n_mx) v(xi.x_p) v(xi.x_n) v(xq.x_p) v(xq.x_n) v(bbi_p) v(bbi_n) v(bbq_p) v(bbq_n) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(lqp) v(lqn) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=1200)
    dt = round(time.time() - t0, 1)
    if p.returncode != 0 or not (d / 'tran.txt').exists():
        res = dict(tag=tag, rc=p.returncode, err=(p.stdout + p.stderr)[-400:])
        print(json.dumps(res), flush=True)
        return res
    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = ['rfip', 'rfin', 'rfqp', 'rfqn', 'xip', 'xin', 'xqp', 'xqn', 'bbip', 'bbin', 'bbqp', 'bbqn',
            'gip', 'gin', 'gqp', 'gqn', 'lip', 'lin', 'lqp', 'lqn', 'vb', 'txip', 'txin', 'txqp', 'txqn', 'ivdd']
    x = dict(zip(cols, data[:, 1:].T, strict=True))

    t_s, t_e = 22.0, 62.0
    w = (t >= t_s) & (t <= t_e)
    if lo_mode == 'cml3_mute':
        res = dict(
            var=variant, mode=lo_mode, corner=f'{corner}/{vdd}V',
            gate_max_V=round(float(max(np.max(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))), 5),
            gate_ripple_mVpp=round(float(max(np.ptp(x[k][w]) for k in ('gip', 'gin', 'gqp', 'gqn'))) * 1000, 5),
            bb_ripple_mVpp=round(float(max(np.ptp((x['bbip']-x['bbin'])[w]), np.ptp((x['bbqp']-x['bbqn'])[w]))) * 1000, 5),
            txlo_ripple_mVpp=round(float(max(np.ptp(x[k][w]) for k in ('txip', 'txin', 'txqp', 'txqn'))) * 1000, 5),
            ivdd_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
            sec=dt,
        )
        print(json.dumps(res), flush=True)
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
        var=variant, mode=lo_mode, corner=f'{corner}/{vdd}V',
        vb=round(float(np.mean(x['vb'][w])), 3),
        lo_pin_i_mVpk=round(abs(ph(x['lip'] - x['lin'], 2400.0)) * 1000, 1),
        lo_pin_q_mVpk=round(abs(ph(x['lqp'] - x['lqn'], 2400.0)) * 1000, 1),
        miss=f'{paths_miss}/8 ({misses}/{8*n_per})',
        vgs_off_V=round(worst_off, 3),
        vgs_on_V=round(lowest_on, 3),
        bb_i_mVpk=round(abs(bbi) * 1000, 2),
        bb_q_mVpk=round(abs(bbq) * 1000, 2),
        conv_gain_i_VV=round(abs(bbi) / abs(rf_in), 3),
        conv_gain_q_VV=round(abs(bbq) / abs(rf_in), 3),
        bb_qi_deg=round(float(np.angle(bbq * bbi.conjugate(), deg=True)), 2),
        txlo_ip_vpp=round(float(np.ptp(x['txip'][w])), 3),
        txlo_in_vpp=round(float(np.ptp(x['txin'][w])), 3),
        txlo_qp_vpp=round(float(np.ptp(x['txqp'][w])), 3),
        txlo_qn_vpp=round(float(np.ptp(x['txqn'][w])), 3),
        txlo_min_vpp=round(min(float(np.ptp(x[k][w])) for k in ('txip', 'txin', 'txqp', 'txqn')), 3),
        txlo_qi_deg=round(float(np.angle(txq * txi.conjugate(), deg=True)), 2),
        ivdd_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
        sec=dt,
    )
    print(json.dumps(res), flush=True)
    return res


if __name__ == '__main__':
    corners = [('tt', 3.30, 27), ('ff', 3.35, 22), ('ss', 3.15, 32), ('ss', 3.50, 32)]
    jobs = []
    for var in ('v11_rcx', 'v12_rcx'):
        for mode in ('cml3', 'int2'):
            for c, v, t in corners:
                jobs.append((var, mode, c, v, t))
    jobs.append(('v12_rcx', 'cml3_mute', 'tt', 3.30, 27))
    jobs.append(('v12_rcx', 'cml3_mute', 'ff', 3.35, 22))
    out = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(run_case, jobs):
            out.append(r)
    (WD / 'txbuf_r6_post_rcx.json').write_text(json.dumps(out, indent=2) + '\n')
    print('ALL DONE ->', WD / 'txbuf_r6_post_rcx.json')
