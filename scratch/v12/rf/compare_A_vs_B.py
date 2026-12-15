#!/usr/bin/env python3
"""Fast, exact SPICE comparison of V11 vs Option A variants vs Option B-DIFF across TT/FF/SS (3.15..3.50V)
and LO modes (cml3, int2, pass1) using the exact extracted external_contact_lo (lo_ext + SPEF LO trunk + lo_txbuf r6) + rxmix_quad!"""
import gzip, json, re, subprocess, sys, time
import os as _os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[3]
PDK = _os.environ.get('PDK_ROOT', '/foss/pdks') + '/gf180mcuD/libs.tech/ngspice'
NGSPICE = _os.environ.get('NGSPICE', 'ngspice')
WD = Path(_os.environ.get('V12_RF_SCRATCH', '/tmp/v12-rf')) / 'ab_sweep'
WD.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(REPO / 'projects/programmable_transceiver_platform/analog/timing'))
import timing_flow as tf

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'

# Option B-DIFF: AC-coupled offset-free dual 5T CML-to-CMOS LO restorer + 2-stage CMOS driver (~2.4 mA, 0 uA when en=0, zero self-bias!)
OPT_B_DIFF = """
.subckt pt_rxmix_lorst lo_p lo_n lo_gp lo_gn en enb VDD VSS
* Gated bias & VCM (~160 uA ref + ~100 uA VCM divider when en=1; 0.000 uA when en=0)
XBP vbt enb VDD VDD pfet_03v3 w=12u l=0.28u
XRB vbt nb VSS ppolyf_u_1k r_width=1u r_length=14u
XMB nb nb VSS VSS nfet_03v3 w=6u l=0.5u
XMN_NB nb enb VSS VSS nfet_03v3 w=2u l=0.28u

XRV1 vbt vcm_lo VSS ppolyf_u_1k r_width=1u r_length=11u
XRV2 vcm_lo vcm_bot VSS ppolyf_u_1k r_width=1u r_length=22u
XMN_VB vcm_bot en VSS VSS nfet_03v3 w=4u l=0.28u

* AC-coupling & DC offset cancellation right at rxmix input (10x10 um MIM = 200 fF, 8k poly -> tau=1.6 ns, f_hp=100 MHz << 2.4 GHz)
XCAP_P ap lo_p cap_mim_2f0_m4m5_noshield c_width=10u c_length=10u
XCAP_N an lo_n cap_mim_2f0_m4m5_noshield c_width=10u c_length=10u
XRAC_P ap vcm_lo VSS ppolyf_u_1k r_width=1u r_length=8u
XRAC_N an vcm_lo VSS ppolyf_u_1k r_width=1u r_length=8u

* Dual symmetric 5T active-mirror CML-to-CMOS converters (zero quiescent oscillation, 0 ps systematic P/N skew)
XMTP s_tp nb VSS VSS nfet_03v3 w=36u l=0.5u
XMPN1 mp an s_tp VSS nfet_03v3 w=20u l=0.28u
XMPN2 cp ap s_tp VSS nfet_03v3 w=20u l=0.28u
XMPP1 mp mp vbt VDD pfet_03v3 w=20u l=0.28u
XMPP2 cp mp vbt VDD pfet_03v3 w=20u l=0.28u
XMPLO cp enb VSS VSS nfet_03v3 w=2u l=0.28u

XMTN s_tn nb VSS VSS nfet_03v3 w=36u l=0.5u
XMNN1 mn ap s_tn VSS nfet_03v3 w=20u l=0.28u
XMNN2 cn an s_tn VSS nfet_03v3 w=20u l=0.28u
XMNP1 mn mn vbt VDD pfet_03v3 w=20u l=0.28u
XMNP2 cn mn vbt VDD pfet_03v3 w=20u l=0.28u
XMNLO cn enb VSS VSS nfet_03v3 w=2u l=0.28u

* Threshold-matched 4:1 first CMOS inverter (20u PMOS matches 20u PMOS mirror!) -> 32u/16u quad gate driver
XP1P dp cp VDD VDD pfet_03v3 w=20u l=0.28u
XN1P dp cp VSS VSS nfet_03v3 w=5u l=0.28u
XP1N dn cn VDD VDD pfet_03v3 w=20u l=0.28u
XN1N dn cn VSS VSS nfet_03v3 w=5u l=0.28u

XP2P lo_gp dp VDD VDD pfet_03v3 w=32u l=0.28u
XN2P lo_gp dp VSS VSS nfet_03v3 w=16u l=0.28u
XP2N lo_gn dn VDD VDD pfet_03v3 w=32u l=0.28u
XN2N lo_gn dn VSS VSS nfet_03v3 w=16u l=0.28u
.ends
"""

def mod_lo_ext(raw, variant):
    if variant in ('v11', 'optB_diff'):
        return raw
    lines = []
    for l in raw.splitlines():
        if variant == 'optA_div66':
            # Fixed divider ATB_VB = 0.66 * VDD (13.6k / 26.4k -> 2.18V at 3.3V), keeping existing Rload=170 ohm
            if l.startswith('XXRV1 '):
                t = l.split(); lines.append(f'XRV1_M {t[1]} ATB_VB {t[3]} ppolyf_u_1k r_width=1u r_length=13.6u'); continue
            if l.startswith('XXRV2 '):
                t = l.split(); lines.append(f'XRV2_M ATB_VB {t[2]} {t[3]} ppolyf_u_1k r_width=1u r_length=26.4u'); continue
            if l.startswith(('XXMR ', 'XXRT0 ', 'XXRT1 ', 'XXRT2 ', 'XXRT3 ')):
                continue
        elif variant == 'optA_div63':
            # Fixed divider ATB_VB = 0.63 * VDD (14.8k / 25.2k -> 2.08V at 3.3V)
            if l.startswith('XXRV1 '):
                t = l.split(); lines.append(f'XRV1_M {t[1]} ATB_VB {t[3]} ppolyf_u_1k r_width=1u r_length=14.8u'); continue
            if l.startswith('XXRV2 '):
                t = l.split(); lines.append(f'XRV2_M ATB_VB {t[2]} {t[3]} ppolyf_u_1k r_width=1u r_length=25.2u'); continue
            if l.startswith(('XXMR ', 'XXRT0 ', 'XXRT1 ', 'XXRT2 ', 'XXRT3 ')):
                continue
        elif variant == 'optA_div64_r220':
            # ATB_VB = 0.64 * VDD (14.4k / 25.6k -> 2.11V at 3.3V) + Rload raised 170 -> 222 ohm (4 x 2.25u/2.0u) so Itail stays <= 8.6 mA EM limit at FF 3.35V!
            if l.startswith('XXRV1 '):
                t = l.split(); lines.append(f'XRV1_M {t[1]} ATB_VB {t[3]} ppolyf_u_1k r_width=1u r_length=14.4u'); continue
            if l.startswith('XXRV2 '):
                t = l.split(); lines.append(f'XRV2_M ATB_VB {t[2]} {t[3]} ppolyf_u_1k r_width=1u r_length=25.6u'); continue
            if l.startswith(('XXMR ', 'XXRT0 ', 'XXRT1 ', 'XXRT2 ', 'XXRT3 ')):
                continue
            if 'lo_ext__p_ppolyf_u_1k_w2p25_l1p5' in l and l.startswith('XXD'):
                t = l.split()
                lines.append(f'{t[0]}_M {t[1]} {t[2]} {t[3]} ppolyf_u_1k r_width=2.25u r_length=2.0u')
                continue
        lines.append(l)
    return '\n'.join(lines) + '\n'


def run_case(job):
    variant, lo_mode, corner, vdd, temp = job
    tag = f'{variant}_{lo_mode}_{corner}_{vdd}'
    d = WD / tag
    d.mkdir(parents=True, exist_ok=True)

    for name in ('diff_clk_rx.ext.spice', 'refpad.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))
    lo_raw = gzip.decompress((V10 / 'models/lo_ext.ext.spice.gz').read_bytes()).decode()
    (d / 'lo_ext.ext.spice').write_text(mod_lo_ext(lo_raw, variant))

    # Extract external_contact_lo subckt from contact.spice
    parent = (OLD / 'distributed/matched-max/contact.spice').read_text()
    sub_body = '.subckt external_contact_lo' + parent.split('.subckt external_contact_lo')[1].split('.ends external_contact_lo')[0] + '.ends external_contact_lo\n'
    sub_lines = []
    for line in sub_body.splitlines():
        if line.startswith('VEXT '):
            line = f'VEXT ext 0 {vdd if lo_mode in ("cml3", "pass1") else 0}'
        elif line.startswith('VINT '):
            line = f'VINT int 0 {vdd if lo_mode in ("cml3", "int2") else 0}'
        elif line.startswith('VCSL '):
            line = f'VCSL cmlsel 0 {vdd if lo_mode == "cml3" else 0}'
        elif line.startswith('VLI') and lo_mode == 'int2':
            leg = line.split()[0][3:]
            ph = '1.0416666666666667e-10' if leg.startswith('q') else '0'
            amp = '0.6' if leg.endswith('p') else '-0.6'
            line = f'VLI{leg} loi{leg} 0 sin(1.7 {amp} 2400000000.0 {ph})'
        elif line.startswith('VS') and lo_mode == 'int2':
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

    # Passive mixer conversion test bench (50 ohm RF source around VCM=VDD/2 at 2425 MHz -> 25 MHz IF into 1.5k || 1pF load so 1 IF period = 40ns!)
    rx_block = ""
    if variant == 'optB_diff':
        rx_block = OPT_B_DIFF + f"""
VEN rx_en 0 {vdd}
VENB rx_enb 0 0
XLORST_I lip lin gip gin rx_en rx_enb VDD 0 pt_rxmix_lorst
XLORST_Q lqp lqn gqp gqn rx_en rx_enb VDD 0 pt_rxmix_lorst
Cgip gip 0 18f
Cgin gin 0 18f
Cgqp gqp 0 18f
Cgqn gqn 0 18f
"""
        gi_p, gi_n, gq_p, gq_n = 'gip', 'gin', 'gqp', 'gqn'
    else:
        gi_p, gi_n, gq_p, gq_n = 'lip', 'lin', 'lqp', 'lqn'

    deck = f"""* Fast exact LO + passive mixer quad + lo_txbuf r6 corner evaluation
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.temp {temp}
.options klu method=gear reltol=1e-3
.include lo_ext.ext.spice
.include diff_clk_rx.ext.spice
.include refpad.spice
.include lo_txbuf.ext.spice
{chr(10).join(sub_lines)}
VDD VDD 0 {vdd}
VVCM vcm 0 {vdd/2}
VRF_P rfp_src vcm sin(0 0.025 2425e6)
VRF_N rfn_src vcm sin(0 -0.025 2425e6)
RRF_P rfp_src rfp 100
RRF_N rfn_src rfn 100
Xcontact_lo lip lin lqp lqn VDD external_contact_lo
* Exact rxmix_quad parasitic wire C on lip/lin/lqp/lqn inside rxmix (~45 fF per leg)
Clip_par lip 0 45f
Clin_par lin 0 45f
Clqp_par lqp 0 45f
Clqn_par lqn 0 45f
{rx_block}
* Exact 24-transistor passive quads I & Q (6 x 5u/0.28u per branch)
XQI_1 rfp {gi_p} xip 0 nfet_03v3 w=5u l=0.28u m=6
XQI_2 rfn {gi_p} xin 0 nfet_03v3 w=5u l=0.28u m=6
XQI_3 rfp {gi_n} xin 0 nfet_03v3 w=5u l=0.28u m=6
XQI_4 rfn {gi_n} xip 0 nfet_03v3 w=5u l=0.28u m=6
Rload_ip xip vcm 2k
Rload_in xin vcm 2k
Cload_ip xip vcm 1p
Cload_in xin vcm 1p

XQQ_1 rfp {gq_p} xqp 0 nfet_03v3 w=5u l=0.28u m=6
XQQ_2 rfn {gq_p} xqn 0 nfet_03v3 w=5u l=0.28u m=6
XQQ_3 rfp {gq_n} xqn 0 nfet_03v3 w=5u l=0.28u m=6
XQQ_4 rfn {gq_n} xqp 0 nfet_03v3 w=5u l=0.28u m=6
Rload_qp xqp vcm 2k
Rload_qn xqn vcm 2k
Cload_qp xqp vcm 1p
Cload_qn xqn vcm 1p

.save v(rfp) v(rfn) v(xip) v(xin) v(xqp) v(xqn) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD)
.control
set num_threads=1
set wr_singlescale
option interp
tran 5p 55n 0n 5p
wrdata tran.txt v(rfp) v(rfn) v(xip) v(xin) v(xqp) v(xqn) v({gi_p}) v({gi_n}) v({gq_p}) v({gq_n}) v(lip) v(lin) v(xcontact_lo.vb) v(xcontact_lo.txlo_ip) v(xcontact_lo.txlo_in) v(xcontact_lo.txlo_qp) v(xcontact_lo.txlo_qn) i(VDD)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    p = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=300)
    dt = round(time.time() - t0, 1)
    if p.returncode != 0 or not (d / 'tran.txt').exists():
        return dict(tag=tag, rc=p.returncode, err=(p.stdout + p.stderr)[-300:])
    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    cols = ['rfp', 'rfn', 'xip', 'xin', 'xqp', 'xqn', 'gip', 'gin', 'gqp', 'gqn', 'lip', 'lin', 'vb', 'txip', 'txin', 'txqp', 'txqn', 'ivdd']
    x = dict(zip(cols, data[:, 1:].T, strict=True))

    # Analyze [15..55 ns] = 1 full 25 MHz IF cycle = 96 LO cycles at 2.4 GHz!
    t_s, t_e = 15.0, 55.0
    n_per = int(round((t_e - t_s) * 2.4))
    edges = t.searchsorted(t_s + np.arange(n_per + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    misses = 0
    paths_miss = 0
    worst_off = -999.0
    lowest_on = 999.0
    for g_k, rf_k, x_k in [
        ('gip', 'rfp', 'xip'), ('gip', 'rfn', 'xin'), ('gin', 'rfp', 'xin'), ('gin', 'rfn', 'xip'),
        ('gqp', 'rfp', 'xqp'), ('gqp', 'rfn', 'xqn'), ('gqn', 'rfp', 'xqn'), ('gqn', 'rfn', 'xqp'),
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
    ifi = ph(x['xip'] - x['xin'], 25.0)
    ifq = ph(x['xqp'] - x['xqn'], 25.0)
    w = (t >= t_s) & (t <= t_e)
    res = dict(
        var=variant, mode=lo_mode, corner=f'{corner}/{vdd}V',
        vb=round(float(np.mean(x['vb'][w])), 3),
        miss=f'{paths_miss}/8 ({misses})',
        vgs_off=round(worst_off, 3),
        vgs_on=round(lowest_on, 3),
        if_i_mV=round(abs(ifi) * 1000, 2),
        if_q_mV=round(abs(ifq) * 1000, 2),
        qi_deg=round(float(np.angle(ifq * ifi.conjugate(), deg=True)), 1),
        txlo_vpp=round(min(float(np.ptp(x['txip'][w])), float(np.ptp(x['txqp'][w]))), 2),
        ivdd_mA=round(float(-np.mean(x['ivdd'][w])) * 1e3, 2),
        sec=dt,
    )
    print(json.dumps(res), flush=True)
    return res

if __name__ == '__main__':
    corners = [('tt', 3.30, 27), ('ff', 3.35, 22), ('ss', 3.15, 32), ('ss', 3.50, 32)]
    jobs = []
    for var in ('v11', 'optA_div66', 'optA_div63', 'optA_div64_r220', 'optB_diff'):
        for c, v, t in corners:
            jobs.append((var, 'cml3', c, v, t))
        for c, v, t in [('tt', 3.30, 27), ('ss', 3.15, 32), ('ff', 3.35, 22)]:
            jobs.append((var, 'int2', c, v, t))
    out = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(run_case, jobs):
            out.append(r)
    (WD / 'ab_results.json').write_text(json.dumps(out, indent=2) + '\n')
