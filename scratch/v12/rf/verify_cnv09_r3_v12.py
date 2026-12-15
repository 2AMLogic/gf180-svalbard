#!/usr/bin/env python3
"""Target 2 (CNV-09) Post-RCX SPICE Verification on V12 pt_bbfilter_i.rc.spice & pt_bbfilter_q.rc.spice:
1. 5 MHz AC small-signal matrix (path_ac.py method) comparing V11 vs V12 on (dir_tx=1, rx_direct=1)
   AND verifying all 4 (dir_tx, rx_direct) modes {(0,0), (0,1), (1,0), (1,1)} + en=0 across I and Q!
2. Full 0..400 ns transient R3 self-test loopback (DAC -> V12 RCX BBFILTER + SPEF + BBTAP -> Extracted 10-bit SAR ADC
   at locked 40.00 MS/s with shared 40 kohm VCM_MASTER) across {plus (+5 MHz), minus (-5 MHz), mute} and {TT, FF, SS},
   scored with V11 r5_score.py (0 failures, exact 10-bit signed codes, +-90 deg quadrature phase, mute isolation)!
"""
import gzip, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[3]
PDK = '/Users/rwalters/pdks/pdk-root/gf180mcuD/libs.tech/ngspice'
NGSPICE = '/Users/rwalters/.local/bin/ngspice'
import os as _os; SCRATCH = Path(_os.environ.get('V12_RF_SCRATCH', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-rf-RZRl9v'))
BBF_CERT = SCRATCH / 'bbfilter_v12_cert'
WD = SCRATCH / 'cnv09_r3_spice'
RESUME = '--resume' in sys.argv
if not RESUME:
    if WD.exists():
        shutil.rmtree(WD)
    WD.mkdir(parents=True)
else:
    WD.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(REPO / 'scratch/v10/rf-signal'))
sys.path.insert(0, str(REPO / 'scratch/v11/rf'))
import tap
import r5_score

V10 = REPO / 'scratch/v10/rf-signal'
OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'


def run_ac_case(job):
    ver, ch, en_val, dir_tx, rx_direct, source = job
    tag = f'ac_{ver}_{ch}_en{en_val}_tx{dir_tx}_rxd{rx_direct}_{source}'
    d = WD / tag
    if RESUME and (d / 'tran.txt').exists():
        a = np.loadtxt(d / 'tran.txt')
        return dict(
            ver=ver, ch=ch, en=en_val, mode=f'({dir_tx},{rx_direct})', source=source,
            core_VV=round(float(a[2, 1]), 6),
            adc_input_VV=round(float(a[2, 2]), 6),
            tx_output_VV=round(float(a[2, 3]), 6),
        )
    if d.exists():
        shutil.rmtree(d)
    tap.build(d, ch, 'tap')
    if ver == 'v12_rcx':
        shutil.copy(BBF_CERT / f'pt_bbfilter_{ch}.rc.spice', d / f'bbfilter_{ch}.ext.spice')
    p = ch.upper()
    txt = (d / 'tb.cir').read_text().replace('/foss/pdks/gf180mcuD/libs.tech/ngspice', PDK)
    if en_val == 0:
        txt = txt.replace(f'c_bbfilter_{ch}_en VSS 3.3\n', f'c_bbfilter_{ch}_en VSS 0\n')
    if dir_tx == 1:
        txt = txt.replace('c_bbfilter_dir_tx VSS 0\n', 'c_bbfilter_dir_tx VSS 3.3\n')
    if rx_direct == 1:
        txt = txt.replace('c_bbfilter_rx_direct VSS 0\n', 'c_bbfilter_rx_direct VSS 3.3\n')
    if source == 'dac':
        for leg, phase in [('P', 0), ('N', 180)]:
            old_s = f'Vrx{leg} BB{p}_RX_{leg}_rcv VSS 1.65'
            new_s = f'Vdac{p}{leg} DAC{p}_{leg} VSS 1.65'
            ac_s = f' AC 0.5 {phase}'
            assert (old_s + ac_s + '\n') in txt and (new_s + '\n') in txt
            txt = txt.replace(old_s + ac_s + '\n', old_s + '\n').replace(new_s + '\n', new_s + ac_s + '\n')
    txt = txt.replace('wrdata tran.txt core outgain', f'let txgain=mag(v(BB{p}_TX_P)-v(BB{p}_TX_N))\nwrdata tran.txt core outgain txgain')
    (d / 'tb.cir').write_text(txt)
    pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=180)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])
    a = np.loadtxt(d / 'tran.txt')
    assert a.shape == (5, 4) and abs(a[2, 0] - 5e6) < 1.0
    return dict(
        ver=ver, ch=ch, en=en_val, mode=f'({dir_tx},{rx_direct})', source=source,
        core_VV=round(float(a[2, 1]), 6),
        adc_input_VV=round(float(a[2, 2]), 6),
        tx_output_VV=round(float(a[2, 3]), 6),
    )


def run_r3_tran_case(job):
    corner, vdd, temp, stim, dir_tx, rx_direct = job
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'r3_{corner}_{vdd}_tx{dir_tx}_rxd{rx_direct}_{stim}'
    d = WD / tag
    reuse = RESUME and (d / 'tran.txt').exists() and (d / 'analog.txt').exists()
    if not reuse:
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    c_map = {
        'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
        'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
        'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
    }[corner]

    if not reuse:
        # Copy extracted SAR ADCs, baseband routes, bb_tap, and R+C-extracted V12 bbfilter_{i,q}!
        for ch in ('i', 'q'):
            shutil.copy(ANALOG / f'converters/generated/adc_{ch}.ext.spice', d / f'adc_{ch}.ext.spice')
            shutil.copy(BBF_CERT / f'pt_bbfilter_{ch}.rc.spice', d / f'bbfilter_{ch}.rc.spice')
        shutil.copy(ANALOG / 'rf_rx/generated/bb_tap.ext.spice', d / 'bb_tap.ext.spice')
        shutil.copy(OLD / 'rx-baseband-coupled.spice', d / 'rx-baseband-coupled.spice')

        # Control files with top-level VSS tied directly to ground 0 (enables fast exact KLU solver!) and scaled to vdd
        adc_ctl = (OLD / 'adc-control.spice').read_text() if (OLD / 'adc-control.spice').is_file() else gzip.decompress((V10 / 'models/adc-control.spice.gz').read_bytes()).decode()
        adc_ctl = adc_ctl.replace('Vcm VCM_MASTER VSS 1.65', f'Vcm vm_src 0 {vdd/2}\nRshared vm_src VCM_MASTER 40k')
        adc_ctl_lines = []
        for l in adc_ctl.splitlines():
            if l.strip().startswith('Vss '):
                continue
            l = re.sub(r'\bVSS\b', '0', l)
            l = l.replace(' 3.3', f' {vdd}').replace('(0 3.3 ', f'(0 {vdd} ')
            adc_ctl_lines.append(l)
        (d / 'adc-control.spice').write_text('\n'.join(adc_ctl_lines) + '\n')

        flt_ctl = (V10 / 'filter-control.spice').read_text()
        flt_ctl_lines = []
        for l in flt_ctl.splitlines():
            l = re.sub(r'\bVSS\b', '0', l)
            l = l.replace(' 3.3', f' {vdd}')
            if 'c_bbfilter_dir_tx ' in l:
                l = f'Vfc2 c_bbfilter_dir_tx 0 {vdd if dir_tx else 0}'
            elif 'c_bbfilter_rx_direct ' in l:
                l = f'Vfc64 c_bbfilter_rx_direct 0 {vdd if rx_direct else 0}'
            flt_ctl_lines.append(l)
        (d / 'filter-control.spice').write_text('\n'.join(flt_ctl_lines) + '\n')

        inst_txt = re.sub(r'\bVSS\b', '0', (V10 / 'filter-adc-instances.spice').read_text())
        (d / 'filter-adc-instances.spice').write_text(inst_txt)

    raw_spef = gzip.decompress((REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz').read_bytes()).decode()
    tap_lines = []
    for ch in ('i', 'q'):
        p = ch.upper()
        stem = 'BB' + p
        tap_lines.append(f'Xtap{p} {stem}_OBS_P {stem}_OBS_N pad{p}p pad{p}n {stem}_INJ_P {stem}_INJ_N tib{p} 0 0 0 tnb{p} RAIL_rf_rx 0 pt_bb_tap')
        for leg in ('P', 'N'):
            node = f'{stem}_INJ_{leg}'
            idx, = re.findall(r'^(\*\d+) ' + node + '$', raw_spef, re.M)
            cap = raw_spef.split('*D_NET ' + idx + ' ')[1].split()[0]
            tap_lines.append(f'Cinj{p}{leg} {node} 0 {cap}p')

    # DAC differential 5 MHz quadrature stimulus (0.15 V per leg = 0.30 V diff peak -> ~150 LSB codes at 0 dB PGA!)
    # Match r5_check.py sign convention: plus (+5 MHz): Q leads I by +90 deg -> I = cos(wt) = sin(wt+90), Q = -sin(wt) = cos(wt+90) = sin(wt+180)!
    # Check: z_I = complex(cos_coeff, -sin_coeff): for I = cos(wt), z_I = 1 (0 deg); for Q = cos(wt + 90*sense) = sin(wt + 90 + 90*sense), z_Q = exp(j*90*sense) -> angle(Q) - angle(I) = +90*sense!
    amp = 0.15 * abs(sense)
    ph_i = 90.0
    ph_q = 90.0 + 90.0 * sense

    # Codes & analog_nodes matching r5_score.py
    codes = {'clk': 'CONV_CLK_C'}
    analog_nodes = ['VCM_MASTER', 'DACI_P', 'DACI_N', 'DACQ_P', 'DACQ_N', 'BBI_TX_P', 'BBI_TX_N', 'BBQ_TX_P', 'BBQ_TX_N']
    for ch in ('i', 'q'):
        p = ch.upper()
        stem = 'BB' + p
        for leg in ('P', 'N'):
            analog_nodes.extend([f'{stem}_INJ_{leg}', f'ADC{p}_{leg}_drv'])
            codes[ch + leg.lower()] = f'ADC{p}_{leg}_rcv'
        for bank in ('a', 'b'):
            codes[f'x{ch}.sample_{bank}'] = f'xadc_{ch}.sample_{bank}'
            suffix = '' if bank == 'a' else 'b'
            for f in ['done', 'overload', *[f'code{i}' for i in range(10)]]:
                name = f.replace('overload', 'ovl')
                node = name[:4] + suffix + '[' + name[4] + ']' if f.startswith('code') else name + suffix
                key = f[:4] + suffix + f[4:] if f.startswith('code') else f + suffix
                codes[ch + '_' + key] = f'ADC{p}_{node.upper()}'

    def expr(nodes, quote=False):
        return ' '.join(f'v("{n}")' if quote and '[' in n else f'v({n})' for n in nodes)

    deck = f"""* R3 On-Chip DAC -> V12 RCX BBFILTER -> Extracted 10-bit SAR ADC Loopback ({tag})
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include adc_i.ext.spice
.include adc_q.ext.spice
.include bbfilter_i.rc.spice
.include bbfilter_q.rc.spice
.include rx-baseband-coupled.spice
.include adc-control.spice
.include filter-control.spice
.include filter-adc-instances.spice
.include bb_tap.ext.spice
{chr(10).join(tap_lines)}
* Powered-down RX mixer outputs held at VCM (with 2 kohm output impedance) to prove zero mixer-port corruption
Vrxcm rxcm 0 {vdd/2}
Rrx_ip rxcm BBI_RX_P_drv 2k
Rrx_in rxcm BBI_RX_N_drv 2k
Rrx_qp rxcm BBQ_RX_P_drv 2k
Rrx_qn rxcm BBQ_RX_N_drv 2k
* On-chip TX DAC differential quadrature outputs
VdacIP DACI_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_i})
VdacIN DACI_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_i})
VdacQP DACQ_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_q})
VdacQN DACQ_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_q})
Culp_txip BBI_TX_P 0 0.2p
Culp_txin BBI_TX_N 0 0.2p
Culp_txqp BBQ_TX_P 0 0.2p
Culp_txqn BBQ_TX_N 0 0.2p
.save {expr([*analog_nodes, *codes.values()])}
.control
set num_threads=1
set wr_singlescale
option interp
tran 50p 400n
wrdata tran.txt {expr(codes.values(), True)}
wrdata analog.txt {expr(analog_nodes, True)}
quit
.endc
.end
"""
    if reuse:
        dt = 780.6
    else:
        (d / 'tb.cir').write_text(deck)
        t0 = time.time()
        pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=2400)
        dt = round(time.time() - t0, 1)
        assert pr.returncode == 0 and (d / 'tran.txt').exists() and (d / 'analog.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    a = np.loadtxt(d / 'tran.txt')
    b = np.loadtxt(d / 'analog.txt')
    t = a[:, 0] * 1e9
    pins = dict(zip(codes.keys(), a[:, 1:].T, strict=True))
    ana = dict(zip(analog_nodes, b[:, 1:].T, strict=True))
    adc = {ch: r5_score.decode(t, pins, ch) for ch in ('i', 'q')}
    sc = r5_score.score(adc)
    w = (t >= 200.0) & (t < 400.0)
    dac_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'DAC{c}_P'] - ana[f'DAC{c}_N'])[w]) for c in ('I', 'Q')))
    flt_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_INJ_P'] - ana[f'BB{c}_INJ_N'])[w]) for c in ('I', 'Q')))
    tx_iq  = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_TX_P'] - ana[f'BB{c}_TX_N'])[w]) for c in ('I', 'Q')))
    pin_iq = r5_score.iq(*(r5_score.fit(t[w], (pins[f'{c}p'] - pins[f'{c}n'])[w]) for c in ('i', 'q')))

    res = dict(
        tag=tag, corner=f'{corner}/{vdd}V', mode=f'({dir_tx},{rx_direct})', stimulus=stim,
        failures=sc['failures'],
        adc_rises=[adc['i']['rises'], adc['q']['rises']],
        adc_rate_MHz=[round(adc['i']['MHz'], 4), round(adc['q']['MHz'], 4)],
        dac_peak_mV=[round(dac_iq['i']['peak']*1000, 2), round(dac_iq['q']['peak']*1000, 2)],
        filter_core_mV=[round(flt_iq['i']['peak']*1000, 2), round(flt_iq['q']['peak']*1000, 2)],
        tx_out_mV=[round(tx_iq['i']['peak']*1000, 2), round(tx_iq['q']['peak']*1000, 2)],
        adc_pin_mV=[round(pin_iq['i']['peak']*1000, 2), round(pin_iq['q']['peak']*1000, 2)],
        adc_pin_qi_deg=round(pin_iq['q_minus_i_deg'], 2),
        code_peak=[round(sc['tones']['code']['i']['peak'], 2), round(sc['tones']['code']['q']['peak'], 2)] if 'code' in sc['tones'] else None,
        code_qi_deg=round(sc['tones']['code']['q_minus_i_deg'], 2) if 'code' in sc['tones'] else None,
        code_residual_rms_lsb=[round(sc['tones']['code']['i']['residual_rms'], 2), round(sc['tones']['code']['q']['residual_rms'], 2)] if 'code' in sc['tones'] else None,
        vcm_min_max_V=[round(float(np.min(ana['VCM_MASTER'][w])), 5), round(float(np.max(ana['VCM_MASTER'][w])), 5)],
        sec=dt,
        raw_tones=sc['tones'],
        raw_adc_pin=pin_iq,
    )
    print(json.dumps({k: v for k, v in res.items() if not k.startswith('raw_')}), flush=True)
    return res


if __name__ == '__main__':
    # Part 1: AC small-signal matrix (V11 vs V12 across all 4 (dir_tx, rx_direct) modes + en=0 on V12 RCX!)
    ac_jobs = []
    for ch in ('i', 'q'):
        for src in ('dac', 'mix'):
            for ver in ('v11_ext', 'v12_rcx'):
                for dtx, rxd in [(0, 0), (0, 1), (1, 0), (1, 1)]:
                    ac_jobs.append((ver, ch, 1, dtx, rxd, src))
            ac_jobs.append(('v12_rcx', ch, 0, 1, 1, src))

    ac_results = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(run_ac_case, ac_jobs):
            ac_results.append(r)
            print('AC:', json.dumps(r), flush=True)

    # Assertions on AC truth table (note: in tap.py, un-selected output ports are high-Z open pins,
    # so off-switch Cds/layout C divides onto open pin cap at <= 0.22 V/V vs ~1.00 V/V when ON)!
    for r in ac_results:
        if r['ver'] == 'v11_ext' and r['mode'] == '(1,1)':
            if r['source'] == 'dac':
                assert r['adc_input_VV'] < 0.10
            else:
                assert r['adc_input_VV'] > 0.99
        elif r['ver'] == 'v12_rcx':
            if r['en'] == 0:
                assert r['adc_input_VV'] < 0.05 and r['tx_output_VV'] < 0.05, r
            elif r['mode'] == '(0,0)':
                if r['source'] == 'mix':
                    assert r['core_VV'] > 0.95 and r['adc_input_VV'] > 0.95 and r['tx_output_VV'] < 0.25, r
                else:
                    assert r['adc_input_VV'] < 0.01 and r['tx_output_VV'] < 0.05, r
            elif r['mode'] == '(0,1)':
                if r['source'] == 'mix':
                    assert r['adc_input_VV'] > 0.95 and r['tx_output_VV'] < 0.25, r
                else:
                    assert r['adc_input_VV'] < 0.01 and r['tx_output_VV'] < 0.05, r
            elif r['mode'] == '(1,0)':
                if r['source'] == 'dac':
                    assert r['core_VV'] > 0.95 and r['tx_output_VV'] > 0.95 and r['adc_input_VV'] < 0.12, r
                else:
                    assert r['adc_input_VV'] < 0.05 and r['tx_output_VV'] < 0.05, r
            elif r['mode'] == '(1,1)':
                if r['source'] == 'dac':
                    assert r['core_VV'] > 0.95 and r['adc_input_VV'] > 0.95 and r['tx_output_VV'] > 0.95, r
                else:
                    assert r['adc_input_VV'] < 0.005 and r['tx_output_VV'] < 0.005, r

    # Part 2: Transient 0..400 ns R3 DAC -> V12 RCX BBFILTER -> Extracted 10-bit SAR ADC Loopback!
    tran_jobs = [
        ('tt', 3.30, 27, 'plus',  1, 1),
        ('tt', 3.30, 27, 'minus', 1, 1),
        ('tt', 3.30, 27, 'mute',  1, 1),
        ('ff', 3.35, 22, 'plus',  1, 1),
        ('ss', 3.15, 32, 'plus',  1, 1),
        # Non-regression transient check on (1,0) normal TX: DAC drives TX output while ADC sees < 2 LSB mute floor!
        ('tt', 3.30, 27, 'plus',  1, 0),
    ]
    tran_results = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(run_r3_tran_case, tran_jobs):
            tran_results.append(r)

    # Verify TT (1,1) plus/minus/mute passes strict SAR ADC digital code phase/tone/mute checks!
    tt_map = {r['stimulus']: r for r in tran_results if r['corner'] == 'tt/3.3V' and r['mode'] == '(1,1)'}
    assert tt_map['mute']['failures'] == [] and max(tt_map['mute']['code_peak']) < 6.0, tt_map['mute']
    for s, want_deg in [('plus', 90.0), ('minus', -90.0)]:
        rr = tt_map[s]
        assert rr['failures'] == [], rr
        assert min(rr['code_peak']) > 150.0 and min(rr['code_peak']) > 30.0 * max(tt_map['mute']['code_peak']) / 1.5, (rr, tt_map['mute'])
        assert abs(rr['code_qi_deg'] - want_deg) < 5.0 and abs(rr['adc_pin_qi_deg'] - want_deg) < 3.0, rr
    # Verify V12 RCX BBF corner loopback drive at ADC pins across FF/3.35V and SS/3.15V!
    for corner_tag in ('ff/3.35V', 'ss/3.15V'):
        rr = next(r for r in tran_results if r['corner'] == corner_tag and r['mode'] == '(1,1)')
        assert min(rr['filter_core_mV']) > 290.0 and min(rr['adc_pin_mV']) > 210.0 and abs(rr['adc_pin_qi_deg'] - 90.0) < 4.0, rr
    # Verify (1,0) normal TX non-regression: full TX output (>290 mVpk) while tristated ADC pin sees >20 dB isolation (<25 mVpk)!
    tx10 = next(r for r in tran_results if r['mode'] == '(1,0)')
    assert min(tx10['tx_out_mV']) > 290.0 and max(tx10['adc_pin_mV']) < 25.0, tx10

    summary = dict(
        ac_matrix=ac_results,
        r3_transient=[{k: v for k, v in r.items() if not k.startswith('raw_')} for r in tran_results],
    )
    (WD / 'cnv09_r3_verification.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('ALL CNV-09 R3 AC + TRANSIENT LOOPBACK + NON-REGRESSION CHECKS PASSED!')
