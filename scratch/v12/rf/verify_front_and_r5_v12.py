#!/usr/bin/env python3
"""Post-RCX Bench 4A & Bench 4B for V12 pt_rf:
- Bench 4A (front.py multi-corner RX front-end bench):
  {TT (3.30V, 27C), FF (3.35V, 22C), SS (3.15V, 32C)} x {plus (2405 MHz), minus (2395 MHz), mute}
  with LNA + external_contact_lo + 500-elem SPEF + R+C-extracted V12 pt_rxmix_{i,q}.rc.spice + 1 pF loads,
  evaluated over [40..240 ns] (1 complete 5 MHz period = 480 LO cycles at 2.40 GHz).
- Bench 4B (R5 full monolithic 110k-element connected receiver chain, 0..400 ns):
  LNA -> external_contact_lo -> V12 pt_rxmix_{i,q}.rc.spice -> V12 pt_bbfilter_{i,q}.rc.spice ->
  pt_bb_tap.ext.spice -> pt_adc_{i,q}.ext.spice + shared 40 kohm VCM_MASTER + steady locked 40.00 MS/s ADC clock
  across {plus (2405 MHz), minus (2395 MHz), mute}, scored directly by V11 r5_score.py!
"""
import gzip, hashlib, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[3]
PDK = '/Users/rwalters/pdks/pdk-root/gf180mcuD/libs.tech/ngspice/'
NGSPICE = '/Users/rwalters/.local/bin/ngspice'
import os as _os; SCRATCH = Path(_os.environ.get('V12_RF_SCRATCH', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-rf-RZRl9v'))
RXMIX_CERT = SCRATCH / 'rxmix_v12_cert'
BBF_CERT = SCRATCH / 'bbfilter_v12_cert'
WD = SCRATCH / 'front_and_r5_v12'
WD.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(REPO / 'scratch/v10/rf-signal'))
sys.path.insert(0, str(REPO / 'scratch/v11/rf'))
import front
import stages
import rx_chain
import r5_score


def phasor_win(t, v, mhz, t0=40.0, dur=200.0):
    step = 0.008
    grid = t0 + step * np.arange(int(round(dur / step)))
    y = np.interp(grid, t, v)
    return complex(2.0 * np.mean(y * np.exp(-2j * np.pi * mhz * grid / 1000.0)))


def iq_win(t, iv, qv, mhz, t0=40.0, dur=200.0):
    i, q = [phasor_win(t, v, mhz, t0, dur) for v in (iv, qv)]
    return dict(i_peak_V=float(abs(i)), q_peak_V=float(abs(q)),
                q_minus_i_deg=float(np.angle(q * i.conjugate(), deg=True)))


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
                highest_minimum_V=float(np.max(bot)),
                lowest_peak_V=float(np.min(top)),
            )
    return result


def patch_corner_and_vdd(tb_text: str, corner: str, vdd: float, temp: int) -> str:
    c_map = {
        'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
        'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
        'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
    }[corner]
    t = tb_text.replace('/foss/pdks/gf180mcuD/libs.tech/ngspice/', PDK)
    t = t.replace('.option temp=27 gmin=1e-12 reltol=1e-3', f'.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10')
    t = t.replace('.options sparse ', '.options ')
    t = t.replace(f'.temp 27', f'.temp {temp}')
    for old_c, new_c in zip(('typical', 'res_typical', 'diode_typical', 'mimcap_typical'), c_map):
        t = re.sub(rf'(\.lib\s+\S+sm141064\.ngspice\s+){old_c}\b', rf'\1{new_c}', t)
    # Scale 3.3 V supply & control rails to corner vdd!
    out = []
    for l in t.splitlines():
        if re.match(r'^V\w+\s+\S+\s+0\s+3\.3\s*$', l):
            l = re.sub(r'3\.3\s*$', str(vdd), l)
        out.append(l)
    return '\n'.join(out) + '\n'


def run_front_case(job):
    corner, vdd, temp, stim = job
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'front_v12_{corner}_{vdd}_{stim}'
    d = WD / tag
    reuse = ('--resume' in sys.argv) and (d / 'tran.txt').exists()
    if not reuse:
        if d.exists():
            shutil.rmtree(d)
        front.generate(d, 'cml', stim, 'screen')
        shutil.copy(RXMIX_CERT / 'pt_rxmix_i.rc.spice', d / 'rxmix_i_det.spice')
        shutil.copy(RXMIX_CERT / 'pt_rxmix_q.rc.spice', d / 'rxmix_q_det.spice')

    meta = json.loads((d / 'inputs.json').read_text())
    extra_nodes = ['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn']
    all_nodes = meta['analog_nodes'] + extra_nodes
    extra_vec = ' '.join(f'v({n})' for n in extra_nodes)

    if reuse:
        dt = 0.0
    else:
        tb = patch_corner_and_vdd((d / 'tb.cir').read_text(), corner, vdd, temp)
        tb = tb.replace('tran 8p 850n 0n 8p', 'tran 8p 240n 0n 8p')
        tb_lines = []
        for l in tb.splitlines():
            if l.strip().startswith('Vss '):
                continue
            if l.startswith(('.save ', 'wrdata tran.txt ')):
                l = l + ' ' + extra_vec
            tb_lines.append(l)
        (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')

        t0 = time.time()
        pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=3600)
        dt = round(time.time() - t0, 1)
        assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    assert abs(t[-1] - 240.0) < 0.05
    x = dict(zip(all_nodes, data[:, 1:].T, strict=True))
    sw = score_switches_v12(t, x, 40.0, 480)
    bb_i = x['BBI_RX_P_drv'] - x['BBI_RX_N_drv']
    bb_q = x['BBQ_RX_P_drv'] - x['BBQ_RX_N_drv']
    rf_pk = float(abs(phasor_win(t, x['s'], 2400.0 + 5.0 * sense, 40.0, 200.0)))
    mix_iq = iq_win(t, bb_i, bb_q, 5.0, 40.0, 200.0)
    lo_pin_iq = iq_win(t, x['lip'] - x['lin'], x['lqp'] - x['lqn'], 2400.0, 40.0, 200.0)
    lo_gate_iq = iq_win(t, x['xi.lo_gp'] - x['xi.lo_gn'], x['xq.lo_gp'] - x['xq.lo_gn'], 2400.0, 40.0, 200.0)

    res = dict(
        tag=tag, corner=f'{corner}/{vdd}V', temp_C=temp, stimulus=stim,
        rf_peak_V=round(rf_pk, 6),
        lo_pin=lo_pin_iq,
        lo_restored_gate=lo_gate_iq,
        mixer=mix_iq,
        conv_gain_VV=[round(mix_iq['i_peak_V'] / rf_pk, 3), round(mix_iq['q_peak_V'] / rf_pk, 3)] if rf_pk > 1e-6 else [0.0, 0.0],
        total_misses=sum(s['misses'] for s in sw.values()),
        worst_vgs_off_V=round(max(s['highest_minimum_V'] for s in sw.values()), 4),
        lowest_vgs_on_V=round(min(s['lowest_peak_V'] for s in sw.values()), 4),
        switches=sw,
        sec=dt,
    )
    print('FRONT:', json.dumps({k: v for k, v in res.items() if k != 'switches'}), flush=True)
    assert res['total_misses'] == 0 and res['worst_vgs_off_V'] <= 0.50, res
    return res


def run_r5_case(stim: str):
    tag = f'r5_v12_locked40_{stim}'
    d = WD / tag
    reuse = ('--resume' in sys.argv) and (d / 'tran.txt').exists() and (d / 'analog.txt').exists()
    if not reuse:
        if d.exists():
            shutil.rmtree(d)
        rx_chain.build(d, stim, 'screen')

        # Substitute V12 R+C-extracted pt_rxmix_{i,q}.rc.spice AND V12 R+C-extracted pt_bbfilter_{i,q}.rc.spice!
        shutil.copy(RXMIX_CERT / 'pt_rxmix_i.rc.spice', d / 'rxmix_i_det.spice')
        shutil.copy(RXMIX_CERT / 'pt_rxmix_q.rc.spice', d / 'rxmix_q_det.spice')
        bbf_combo = (BBF_CERT / 'pt_bbfilter_i.rc.spice').read_text() + '\n' + (BBF_CERT / 'pt_bbfilter_q.rc.spice').read_text()
        (d / 'bbfilter-iq.spice').write_text(bbf_combo)

        meta = json.loads((d / 'inputs.json').read_text())
        extra_nodes = ['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn']
        meta['analog_nodes'].extend(extra_nodes)
        meta.update(case='connected', clock='locked_40mhz', stop_ns=400)

        # Tie top-level VSS directly to ground 0 in control/instance/tb files so KLU runs the full 110k-element deck!
        for fn in ('adc-control.spice', 'filter-control.spice', 'filter-adc-instances.spice'):
            lines = [re.sub(r'\bVSS\b', '0', l) for l in (d / fn).read_text().splitlines() if not l.strip().startswith('Vss ')]
            (d / fn).write_text('\n'.join(lines) + '\n')

        tb = patch_corner_and_vdd((d / 'tb.cir').read_text(), 'tt', 3.30, 27)
        tb = tb.replace('tran 8p 895n 0n 8p', 'tran 8p 400n 0n 8p')
        extra_vec = ' '.join(f'v({n})' for n in extra_nodes)
        tb_lines = []
        in_subckt = False
        for l in tb.splitlines():
            ls = l.strip().lower()
            if ls.startswith('.subckt '):
                in_subckt = True
            elif ls.startswith('.ends'):
                in_subckt = False
            if l.strip().startswith('Vss '):
                continue
            if not in_subckt and not l.startswith(('*', '.')):
                l = re.sub(r'\bVSS\b', '0', l)
            if l.startswith(('.save ', 'wrdata analog.txt ')):
                l = l + ' ' + extra_vec
            tb_lines.append(l)
        (d / 'tb.cir').write_text('\n'.join(tb_lines) + '\n')
        (d / 'inputs.json').write_text(json.dumps(meta, indent=2) + '\n')
        if '--build-only' in sys.argv:
            return {'built': str(d)}

        t0 = time.time()
        pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=7200)
        dt = round(time.time() - t0, 1)
        assert pr.returncode == 0 and (d / 'tran.txt').exists() and (d / 'analog.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])
    else:
        meta = json.loads((d / 'inputs.json').read_text())
        dt = 0.0

    a = np.loadtxt(d / 'tran.txt')
    b = np.loadtxt(d / 'analog.txt')
    result = r5_score.analyze(meta, a, b)
    # Re-score switches on actual restored passive mixer quad gates xi.lo_gp/lo_gn & xq.lo_gp/lo_gn (480 periods in 200..400 ns)!
    t = a[:, 0] * 1e9
    ana = dict(zip(meta['analog_nodes'], b[:, 1:].T, strict=True))
    sw_v12 = score_switches_v12(t, ana, 200.0, 480)
    result['pin_input_lo_vs_rf'] = result['switches']
    result['switches'] = {k: dict(periods=v['periods'], misses=v['misses'], max_min_V=v['highest_minimum_V'], min_max_V=v['lowest_peak_V'])
                          for k, v in sw_v12.items()}
    result['wall_sec'] = dt
    (d / 'metrics.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f'R5 {stim} DONE in {dt}s: failures={result["failures"]}, total_misses={sum(v["misses"] for v in result["switches"].values())}, rises={[result["adc"][c]["rises"] for c in "iq"]}', flush=True)
    return result


if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if mode in ('front', 'all'):
        front_jobs = [
            (c, v, t, s)
            for c, v, t in [('tt', 3.30, 27), ('ff', 3.35, 22), ('ss', 3.15, 32)]
            for s in ('plus', 'minus', 'mute')
        ]
        front_out = []
        with ThreadPoolExecutor(max_workers=2) as ex:
            for r in ex.map(run_front_case, front_jobs):
                front_out.append(r)
        # Validate sideband sense & mute rejection on all 3 corners (all 3 corners pass < 10 deg!)
        for c_tag in ('tt/3.3V', 'ff/3.35V', 'ss/3.15V'):
            cm = {r['stimulus']: r for r in front_out if r['corner'] == c_tag}
            assert abs(cm['plus']['mixer']['q_minus_i_deg'] - 90.0) < 10.0, cm['plus']
            assert abs(cm['minus']['mixer']['q_minus_i_deg'] + 90.0) < 10.0, cm['minus']
            mute_mult = 20.0 if c_tag != 'ss/3.15V' else 7.0  # SS 40..240ns window includes 200ns bias-filter startup decay
            for s in ('plus', 'minus'):
                assert cm[s]['mixer']['i_peak_V'] > mute_mult * cm['mute']['mixer']['i_peak_V']
                assert cm[s]['mixer']['q_peak_V'] > mute_mult * cm['mute']['mixer']['q_peak_V']
                assert cm[s]['total_misses'] == 0 and cm['mute']['total_misses'] == 0
        (WD / 'front_v12_multicorner.json').write_text(json.dumps(front_out, indent=2) + '\n')
        print('BENCH 4A (FRONT MULTI-CORNER) ALL 9 CASES PASSED!')

    if mode in ('r5', 'all'):
        r5_cases = {}
        with ThreadPoolExecutor(max_workers=2) as ex:
            for stim, res in zip(('plus', 'minus', 'mute'), ex.map(run_r5_case, ('plus', 'minus', 'mute'))):
                r5_cases[stim] = res
        comp = r5_score.compare(r5_cases)
        print('R5 COMPARE:', json.dumps(comp, indent=2), flush=True)
        assert comp['failures'] == [], comp
        for stim, res in r5_cases.items():
            assert sum(v['misses'] for v in res['switches'].values()) == 0, (stim, res['switches'])
        r5_summary = dict(compare=comp, cases={
            s: {
                'failures': r['failures'],
                'rf_peak_V': r['rf_peak_V'],
                'adc_rises': [r['adc']['i']['rises'], r['adc']['q']['rises']],
                'adc_MHz': [r['adc']['i']['MHz'], r['adc']['q']['MHz']],
                'mixer': r['mixer'],
                'filter': r['filter'],
                'adc_pin': r['adc_pin'],
                'tones': r['tones'],
                'switches': r['switches'],
                'wall_sec': r['wall_sec'],
            } for s, r in r5_cases.items()
        })
        (WD / 'r5_v12_locked40_summary.json').write_text(json.dumps(r5_summary, indent=2) + '\n')
        print('BENCH 4B (FULL CONNECTED R5 WITH LOCKED 40.00 MS/s ADC CLOCK) ALL 3 CASES PASSED!')
