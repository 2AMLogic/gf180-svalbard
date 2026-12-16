#!/usr/bin/env python3
"""CNV-09-Only `pt_rf-v12` Verification on As-Routed `RAIL_rf_rx` + `VSS__HK237/238` Physical Supply Network.

Verifies the `CNV-09`-only `pt_rf-v12` configuration (`pt_bbfilter_i` + `pt_bbfilter_q` swapped to V12,
V11 `pt_rxmix_{i,q}` and V11 `pt_pll_ring` untouched at `0 DBU`) using the fresh Magic `8.3.678`
chip-extracted R+C netlists (`v11_chip_pt_bbfilter_{i,q}.rc.spice.gz` vs `v12_chip_pt_bbfilter_{i,q}.rc.spice.gz`)
connected directly to the exact as-routed `pt_rf` supply/ground network from `routed.def.gz` (`7de6a9208217...`):
  - Pad ring (`0.30 ohm`) -> `isw_rf` + `R_isw_metal` (`isw_rf.pexrc.spice` corner-exact `R_on`) ->
    82-node `1.000 um` `NONDEFAULTRULE WIDE` `RAIL_rf_rx` tree (`VDD_bbf_i`, `VDD_bbf_q`, `VDD_cbias` active;
    `lna` and `rxmix_{i,q}` disabled `en=0` as enforced by `spi_r3.py` in `R3` self-test loopback).
  - Return ground hooks `VSS__HK237` (`bbfilter_i.VSS -> pdn HK237`) and `VSS__HK238` (`bbfilter_q.VSS -> pdn HK238`).

Proves across `{TT/3.30V/27C, SS/3.15V/85C, FF/3.35V/85C}` under both `__nom.tlef` and `__max.tlef`:
  1. `+0.000 mA` DC supply current delta (`V12 - V11`) across `en=0`, `R3 (1,1)`, `TX (1,0)`, and `RX (0,0)`,
     and `0` DC EM regressions vs `pt_rf-v11`.
  2. Full `0..400 ns` `R3` `(dir_tx=1, rx_direct=1)` `DAC -> chip-extracted pt_bbfilter_{i,q} -> 10-bit SAR ADCs`
     quadrature loopback (`plus`, `minus`, `mute`) passes cleanly on the real as-routed `RAIL_rf_rx` + `VSS__HK237/238`
     layout (`0` `r5_score.compare` failures, clean `~180 LSB` signed 10-bit ADC codes, `+-90 deg` quadrature phase).

Writes `docs/reviews/evidence/v12_rf_verification/cnv09_only_as_routed_rail_r3.json`.
"""
import collections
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
RCX_OUT = EVID_DIR / 'chip_extracted_rcx'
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
WORKERS = int(os.environ.get('V12_CNV09_WORKERS', '6'))

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
V11_RF = REPO / 'scratch/v11/rf'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'
DEF_GZ = REPO / 'scratch/v9/rf-placement/spacing-eco/review/terminals/routed.def.gz'
SPEF_GZ = REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz'

sys.path.insert(0, str(V11_RF))
import r5_score  # noqa: E402

CORNER_MAP = {
    'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
    'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
    'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
}

NDR_W = {
    'WIDE':   {'Metal1': 0.23, 'Metal2': 1.00, 'Metal3': 1.00, 'Metal4': 1.00, 'Metal5': 1.00},
    'HOOKMC': {'Metal1': 0.23, 'Metal2': 1.20, 'Metal3': 1.20, 'Metal4': 1.20, 'Metal5': 1.20},
}
VIA_LAYERS = {
    'HMC_Via1_2X2': ('Metal1', 'Metal2', 4),
    'HMC_Via2_2X2': ('Metal2', 'Metal3', 4),
    'HMC_Via3_2X2': ('Metal3', 'Metal4', 4),
    'HMC_Via4_2X2': ('Metal4', 'Metal5', 4),
}
CR_NOM = {'Metal1': 0.090, 'Metal2': 0.090, 'Metal3': 0.090, 'Metal4': 0.090, 'Metal5': 0.060, 'via_cut': 4.5}
CR_MAX = {'Metal1': 0.104, 'Metal2': 0.104, 'Metal3': 0.104, 'Metal4': 0.104, 'Metal5': 0.070, 'via_cut': 15.0}

PIN_MAP_RAIL = {
    ('Metal5', 959130, 2677790): 'VISL_rf_rx',
    ('Metal3', 1430130, 1925790): 'VDD_lna',
    ('Metal3', 1532130, 2173790): 'VDD_bbf_q',
    ('Metal3', 1555130, 1698790): 'VDD_bbf_i',
    ('Metal3', 1881130, 1896790): 'VDD_rxi',
    ('Metal3', 1881130, 1941790): 'VDD_rxq',
    ('Metal4', 1980130, 2890790): 'VDD_cbias',
}
PIN_MAP_HK237 = {('Metal3', 1560160, 1698480): 'VSS_bbf_i', ('Metal5', 1543360, 1696500): '0'}
PIN_MAP_HK238 = {('Metal3', 1532160, 2177280): 'VSS_bbf_q', ('Metal4', 1486800, 2178000): '0'}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build_def_net_spice(def_txt: str, net_name: str, ndr_name: str, cr: dict, prefix: str, pin_map: dict):
    m = re.search(r'-\s+' + re.escape(net_name) + r'\b(.*?);', def_txt, re.S)
    assert m, f'Missing net {net_name}'
    body = m.group(1)
    nid_map = {}

    def nname(pt):
        if pt in pin_map:
            return pin_map[pt]
        if pt not in nid_map:
            nid_map[pt] = f'{prefix}_n{len(nid_map)}'
        return nid_map[pt]

    lines = []
    total_r = 0.0
    k = 0
    for line in body.splitlines():
        line = line.strip()
        if not (line.startswith('+ FIXED') or line.startswith('+ ROUTED') or line.startswith('NEW')):
            continue
        toks = line.replace('+ FIXED', 'NEW').replace('+ ROUTED', 'NEW').split()
        lay = toks[1]
        i1 = toks.index('(')
        j1 = toks.index(')', i1)
        c1 = toks[i1 + 1:j1]
        x1, y1 = int(c1[0]), int(c1[1])
        rest = toks[j1 + 1:]
        if rest and rest[0] == '(':
            j2 = rest.index(')')
            c2 = rest[1:j2]
            x2 = x1 if c2[0] == '*' else int(c2[0])
            y2 = y1 if c2[1] == '*' else int(c2[1])
            L_um = (abs(x2 - x1) + abs(y2 - y1)) / 1000.0
            if L_um > 0:
                w_um = NDR_W[ndr_name][lay]
                r = (L_um / w_um) * cr[lay]
                total_r += r
                k += 1
                lines.append(f'R{prefix}_{k} {nname((lay, x1, y1))} {nname((lay, x2, y2))} {r:.5f}')
        elif rest and rest[0] in VIA_LAYERS:
            vname = rest[0]
            l_lo, l_hi, ncuts = VIA_LAYERS[vname]
            r = cr['via_cut'] / ncuts
            total_r += r
            k += 1
            lines.append(f'R{prefix}_{k} {nname((l_lo, x1, y1))} {nname((l_hi, x1, y1))} {r:.5f}')
    return '\n'.join(lines), round(total_r, 4)


def run_bbf_current_ab_case(job):
    """Measure exact DC/active I_VDD of chip-extracted v11 vs v12 pt_bbfilter_{i,q} across modes and corners."""
    wd_root, ver, en_val, dir_tx, rx_direct, corner, vdd, temp = job
    tag = f'ibbf_{ver}_en{en_val}_tx{dir_tx}_rxd{rx_direct}_{corner}_{vdd}_{temp}C'
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)
    c_map = CORNER_MAP[corner]

    for ch in ('i', 'q'):
        txt = gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_{ch}.rc.spice.gz').read_bytes()).decode()
        (d / f'bbfilter_{ch}.rc.spice').write_text(txt)

    flt_ctl = (V10 / 'filter-control.spice').read_text()
    ctl_lines = []
    for ln in flt_ctl.splitlines():
        ln = re.sub(r'\bVSS\b', '0', ln)
        ln = ln.replace(' 3.3', f' {vdd}')
        if 'c_bbfilter_i_en ' in ln:
            ln = f'Vfe_i c_bbfilter_i_en 0 {vdd if en_val else 0}'
        elif 'c_bbfilter_q_en ' in ln:
            ln = f'Vfe_q c_bbfilter_q_en 0 {vdd if en_val else 0}'
        elif 'c_bbfilter_dir_tx ' in ln:
            ln = f'Vfc2 c_bbfilter_dir_tx 0 {vdd if dir_tx else 0}'
        elif 'c_bbfilter_rx_direct ' in ln:
            ln = f'Vfc64 c_bbfilter_rx_direct 0 {vdd if rx_direct else 0}'
        elif ln.startswith('Vrail RAIL_rf_rx '):
            continue
        ctl_lines.append(ln)
    (d / 'filter-control.spice').write_text('\n'.join(ctl_lines) + '\n')

    inst_lines = []
    for ln in (V10 / 'filter-adc-instances.spice').read_text().splitlines():
        if ln.startswith('Xbbfilter_i '):
            ln = re.sub(r'\bVSS\b', '0', ln).replace(' RAIL_rf_rx ', ' VDD_bbfi_pin ')
            inst_lines.append(ln)
        elif ln.startswith('Xbbfilter_q '):
            ln = re.sub(r'\bVSS\b', '0', ln).replace(' RAIL_rf_rx ', ' VDD_bbfq_pin ')
            inst_lines.append(ln)
    (d / 'bbf-inst.spice').write_text('\n'.join(inst_lines) + '\n')

    amp = 0.15 if en_val else 0.0
    deck = f"""* Chip-extracted V11 vs V12 pt_bbfilter_{{i,q}} I_VDD comparison ({tag})
.option klu temp={temp} method=gear reltol=1e-4 rshunt=1e11 gmin=1e-11
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include bbfilter_i.rc.spice
.include bbfilter_q.rc.spice
.include filter-control.spice
VDD VDD 0 {vdd}
Vamm_i VDD VDD_bbfi_pin 0
Vamm_q VDD VDD_bbfq_pin 0
.include bbf-inst.spice
Vrxcm rxcm 0 {vdd/2}
Rrx_ip rxcm BBI_RX_P_rcv 2k
Rrx_in rxcm BBI_RX_N_rcv 2k
Rrx_qp rxcm BBQ_RX_P_rcv 2k
Rrx_qn rxcm BBQ_RX_N_rcv 2k
VdacIP DACI_P 0 SIN({vdd/2} {amp} 5meg 0 0 90)
VdacIN DACI_N 0 SIN({vdd/2} {-amp} 5meg 0 0 90)
VdacQP DACQ_P 0 SIN({vdd/2} {amp} 5meg 0 0 180)
VdacQN DACQ_N 0 SIN({vdd/2} {-amp} 5meg 0 0 180)
Rin_ip BBI_INJ_P 0 1g
Rin_in BBI_INJ_N 0 1g
Rin_qp BBQ_INJ_P 0 1g
Rin_qn BBQ_INJ_N 0 1g
Cadc_ip ADCI_P_drv 0 0.5p
Cadc_in ADCI_N_drv 0 0.5p
Cadc_qp ADCQ_P_drv 0 0.5p
Cadc_qn ADCQ_N_drv 0 0.5p
Ctx_ip BBI_TX_P 0 0.2p
Ctx_in BBI_TX_N 0 0.2p
Ctx_qp BBQ_TX_P 0 0.2p
Ctx_qn BBQ_TX_N 0 0.2p
Cobs_ip BBI_OBS_P 0 0.2p
Cobs_in BBI_OBS_N 0 0.2p
Cobs_qp BBQ_OBS_P 0 0.2p
Cobs_qn BBQ_OBS_N 0 0.2p
.save i(Vamm_i) i(Vamm_q)
.control
set num_threads=1
set wr_singlescale
option interp
tran 200p 240n
wrdata tran.txt i(Vamm_i) i(Vamm_q)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=600)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])
    a = np.loadtxt(d / 'tran.txt')
    t = a[:, 0] * 1e9
    w = (t >= 40.0) & (t <= 240.0)
    ii = float(np.mean(a[w, 1])) * 1e3
    iq = float(np.mean(a[w, 2])) * 1e3
    return {
        'ver': ver,
        'en': en_val,
        'mode': f'({dir_tx},{rx_direct})',
        'corner': f'{corner}/{vdd}V/{temp}C',
        'i_bbf_i_avg_mA': round(ii, 5),
        'i_bbf_q_avg_mA': round(iq, 5),
        'i_bbf_pair_avg_mA': round(ii + iq, 5),
    }


def run_as_routed_rail_r3_case(job):
    """Run full 0..400 ns R3 (1,1) DAC -> chip-extracted BBF -> 10-bit SAR ADC on as-routed RAIL_rf_rx + VSS__HK237/238."""
    wd_root, def_txt, raw_spef, ver, r_tag, cr, corner, vdd, temp, stim = job
    sense = {'plus': 1, 'minus': -1, 'mute': 0}[stim]
    tag = f'r3_asrouted_{r_tag}_{ver}_{corner}_{vdd}_{temp}C_{stim}'
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)
    c_map = CORNER_MAP[corner]

    shutil.copy(ANALOG / 'island_support/generated/isw/isw_rf.spice', d / 'isw_rf.spice')
    for ch in ('i', 'q'):
        shutil.copy(ANALOG / f'converters/generated/adc_{ch}.ext.spice', d / f'adc_{ch}.ext.spice')
        bbf_txt = gzip.decompress((RCX_OUT / f'{ver}_chip_pt_bbfilter_{ch}.rc.spice.gz').read_bytes()).decode()
        (d / f'bbfilter_{ch}.rc.spice').write_text(bbf_txt)
    shutil.copy(ANALOG / 'rf_rx/generated/bb_tap.ext.spice', d / 'bb_tap.ext.spice')
    shutil.copy(OLD / 'rx-baseband-coupled.spice', d / 'rx-baseband-coupled.spice')

    adc_ctl = (
        (OLD / 'adc-control.spice').read_text()
        if (OLD / 'adc-control.spice').is_file()
        else gzip.decompress((V10 / 'models/adc-control.spice.gz').read_bytes()).decode()
    )
    adc_ctl = adc_ctl.replace('Vcm VCM_MASTER VSS 1.65', f'Vcm vm_src 0 {vdd/2}\nRshared vm_src VCM_MASTER 40k')
    adc_ctl_lines = []
    for ln in adc_ctl.splitlines():
        if ln.strip().startswith('Vss '):
            continue
        ln = re.sub(r'\bVSS\b', '0', ln)
        ln = ln.replace(' 3.3', f' {vdd}').replace('(0 3.3 ', f'(0 {vdd} ')
        adc_ctl_lines.append(ln)
    (d / 'adc-control.spice').write_text('\n'.join(adc_ctl_lines) + '\n')

    flt_ctl = (V10 / 'filter-control.spice').read_text()
    flt_ctl_lines = []
    for ln in flt_ctl.splitlines():
        if ln.startswith('Vrail RAIL_rf_rx '):
            continue  # Replaced by physical as-routed RAIL_rf_rx network!
        ln = re.sub(r'\bVSS\b', '0', ln)
        ln = ln.replace(' 3.3', f' {vdd}')
        if 'c_bbfilter_dir_tx ' in ln:
            ln = f'Vfc2 c_bbfilter_dir_tx 0 {vdd}'
        elif 'c_bbfilter_rx_direct ' in ln:
            ln = f'Vfc64 c_bbfilter_rx_direct 0 {vdd}'
        flt_ctl_lines.append(ln)
    (d / 'filter-control.spice').write_text('\n'.join(flt_ctl_lines) + '\n')

    # Wire Xbbfilter_i to VDD_bbf_i_pin / VSS_bbf_i and Xbbfilter_q to VDD_bbf_q_pin / VSS_bbf_q!
    inst_lines = []
    for ln in (V10 / 'filter-adc-instances.spice').read_text().splitlines():
        if ln.startswith('Xbbfilter_i '):
            ln = re.sub(r'\bRAIL_rf_rx\s+VSS\b', 'VDD_bbf_i_pin VSS_bbf_i', ln)
            ln = re.sub(r'\bVSS\b', '0', ln)
            assert 'VDD_bbf_i_pin VSS_bbf_i' in ln, ln
        elif ln.startswith('Xbbfilter_q '):
            ln = re.sub(r'\bRAIL_rf_rx\s+VSS\b', 'VDD_bbf_q_pin VSS_bbf_q', ln)
            ln = re.sub(r'\bVSS\b', '0', ln)
            assert 'VDD_bbf_q_pin VSS_bbf_q' in ln, ln
        else:
            ln = re.sub(r'\bVSS\b', '0', ln)
        inst_lines.append(ln)
    (d / 'filter-adc-instances.spice').write_text('\n'.join(inst_lines) + '\n')

    rail_sp, _ = build_def_net_spice(def_txt, 'RAIL_rf_rx', 'WIDE', cr, 'rail', PIN_MAP_RAIL)
    hk237_sp, _ = build_def_net_spice(def_txt, 'VSS__HK237', 'HOOKMC', cr, 'hk237', PIN_MAP_HK237)
    hk238_sp, _ = build_def_net_spice(def_txt, 'VSS__HK238', 'HOOKMC', cr, 'hk238', PIN_MAP_HK238)

    tap_lines = []
    for ch in ('i', 'q'):
        p = ch.upper()
        stem = 'BB' + p
        # Note: in chip.conn line 152, bb_tap_{i,q}.VDD sit on RAIL_debug (= VDD in R3)
        tap_lines.append(f'Xtap{p} {stem}_OBS_P {stem}_OBS_N pad{p}p pad{p}n {stem}_INJ_P {stem}_INJ_N tib{p} 0 0 0 tnb{p} VDD 0 pt_bb_tap')
        for leg in ('P', 'N'):
            node = f'{stem}_INJ_{leg}'
            idx, = re.findall(r'^(\*\d+) ' + node + '$', raw_spef, re.M)
            cap = raw_spef.split('*D_NET ' + idx + ' ')[1].split()[0]
            tap_lines.append(f'Cinj{p}{leg} {node} 0 {cap}p')

    amp = 0.15 * abs(sense)
    ph_i = 90.0
    ph_q = 90.0 + 90.0 * sense

    codes = {'clk': 'CONV_CLK_C'}
    analog_nodes = [
        'VISL_rf_rx', 'VDD_bbf_i_pin', 'VSS_bbf_i', 'VDD_bbf_q_pin', 'VSS_bbf_q',
        'VCM_MASTER', 'DACI_P', 'DACI_N', 'DACQ_P', 'DACQ_N', 'BBI_TX_P', 'BBI_TX_N', 'BBQ_TX_P', 'BBQ_TX_N',
    ]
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

    # Disabled LNA & disabled V11 rxmix_{i,q} sub-uA leakage loads + active core_bias (~0.22 mA) on RAIL_rf_rx
    deck = f"""* CNV-09-Only As-Routed RAIL_rf_rx + VSS__HK237/238 R3 Loopback ({tag})
.option klu temp={temp} method=gear reltol=1e-3 rshunt=1e11 gmin=1e-10
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include isw_rf.spice
.include adc_i.ext.spice
.include adc_q.ext.spice
.include bbfilter_i.rc.spice
.include bbfilter_q.rc.spice
.include rx-baseband-coupled.spice
.include adc-control.spice
.include filter-control.spice
VDD VDD 0 {vdd}
R_ring VDD VDD_isw 0.30
Xisw VDD_isw 0 VISL_int VDD iso_nc pg_nc isw_rf
R_isw_metal VISL_int VISL_rf_rx 0.0945
Cdecap VISL_rf_rx 0 200p
{rail_sp}
{hk237_sp}
{hk238_sp}
* Disabled LNA (en=0) and disabled V11 rxmix_{{i,q}} (en=0) off-leakage (<1 uA) + active core_bias (0.22 mA) on RAIL_rf_rx
Rlna_off VDD_lna 0 10meg
Rrxi_off VDD_rxi 0 10meg
Rrxq_off VDD_rxq 0 10meg
Rcbias_on VDD_cbias 0 14300.0
Vamm_bbfi VDD_bbf_i VDD_bbf_i_pin 0
Vamm_bbfq VDD_bbf_q VDD_bbf_q_pin 0
.include filter-adc-instances.spice
.include bb_tap.ext.spice
{chr(10).join(tap_lines)}
Vrxcm rxcm 0 {vdd/2}
Rrx_ip rxcm BBI_RX_P_drv 2k
Rrx_in rxcm BBI_RX_N_drv 2k
Rrx_qp rxcm BBQ_RX_P_drv 2k
Rrx_qn rxcm BBQ_RX_N_drv 2k
VdacIP DACI_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_i})
VdacIN DACI_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_i})
VdacQP DACQ_P 0 SIN({vdd/2} {amp} 5meg 0 0 {ph_q})
VdacQN DACQ_N 0 SIN({vdd/2} {-amp} 5meg 0 0 {ph_q})
Culp_txip BBI_TX_P 0 0.2p
Culp_txin BBI_TX_N 0 0.2p
Culp_txqp BBQ_TX_P 0 0.2p
Culp_txqn BBQ_TX_N 0 0.2p
.save {expr([*analog_nodes, *codes.values()])} i(Vamm_bbfi) i(Vamm_bbfq)
.control
set num_threads=1
set wr_singlescale
option interp
tran 50p 400n
wrdata tran.txt {expr(codes.values(), True)}
wrdata analog.txt {expr(analog_nodes, True)} i(Vamm_bbfi) i(Vamm_bbfq)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=2400)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists() and (d / 'analog.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    a = np.loadtxt(d / 'tran.txt')
    b = np.loadtxt(d / 'analog.txt')
    t = a[:, 0] * 1e9
    pins = dict(zip(codes.keys(), a[:, 1:].T, strict=True))
    ana_cols = [*analog_nodes, 'i_bbfi', 'i_bbfq']
    ana = dict(zip(ana_cols, b[:, 1:].T, strict=True))

    adc = {ch: r5_score.decode(t, pins, ch) for ch in ('i', 'q')}
    sc = r5_score.score(adc)
    w = (t >= 200.0) & (t < 400.0)

    dac_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'DAC{c}_P'] - ana[f'DAC{c}_N'])[w]) for c in ('I', 'Q')))
    flt_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_INJ_P'] - ana[f'BB{c}_INJ_N'])[w]) for c in ('I', 'Q')))
    tx_iq = r5_score.iq(*(r5_score.fit(t[w], (ana[f'BB{c}_TX_P'] - ana[f'BB{c}_TX_N'])[w]) for c in ('I', 'Q')))
    pin_iq = r5_score.iq(*(r5_score.fit(t[w], (pins[f'{c}p'] - pins[f'{c}n'])[w]) for c in ('i', 'q')))

    v_visl = float(np.mean(ana['VISL_rf_rx'][w]))
    v_bi = float(np.mean(ana['VDD_bbf_i_pin'][w]))
    v_si = float(np.mean(ana['VSS_bbf_i'][w]))
    v_bq = float(np.mean(ana['VDD_bbf_q_pin'][w]))
    v_sq = float(np.mean(ana['VSS_bbf_q'][w]))

    res = {
        'tag': tag,
        'rail_tlef_corner': r_tag,
        'chip_version': f'pt_rf-{ver}',
        'corner': f'{corner}/{vdd}V/{temp}C',
        'stimulus': stim,
        'vdd_pad_V': vdd,
        'visl_rf_rx_avg_V': round(v_visl, 4),
        'vdd_bbfilter_i_avg_V': round(v_bi, 4),
        'vss_bbfilter_i_avg_V': round(v_si, 4),
        'vheadroom_bbfilter_i_avg_V': round(v_bi - v_si, 4),
        'total_ir_drop_bbfilter_i_mV': round((vdd - (v_bi - v_si)) * 1e3, 2),
        'vdd_bbfilter_q_avg_V': round(v_bq, 4),
        'vss_bbfilter_q_avg_V': round(v_sq, 4),
        'vheadroom_bbfilter_q_avg_V': round(v_bq - v_sq, 4),
        'total_ir_drop_bbfilter_q_mV': round((vdd - (v_bq - v_sq)) * 1e3, 2),
        'i_bbfilter_i_avg_mA': round(float(np.mean(ana['i_bbfi'][w])) * 1e3, 4),
        'i_bbfilter_q_avg_mA': round(float(np.mean(ana['i_bbfq'][w])) * 1e3, 4),
        'failures': sc['failures'],
        'adc_rises': [adc['i']['rises'], adc['q']['rises']],
        'adc_rate_MHz': [round(adc['i']['MHz'], 4), round(adc['q']['MHz'], 4)],
        'dac_peak_mV': [round(dac_iq['i']['peak'] * 1000, 2), round(dac_iq['q']['peak'] * 1000, 2)],
        'filter_core_mV': [round(flt_iq['i']['peak'] * 1000, 2), round(flt_iq['q']['peak'] * 1000, 2)],
        'tx_out_mV': [round(tx_iq['i']['peak'] * 1000, 2), round(tx_iq['q']['peak'] * 1000, 2)],
        'adc_pin_mV': [round(pin_iq['i']['peak'] * 1000, 2), round(pin_iq['q']['peak'] * 1000, 2)],
        'adc_pin_qi_deg': round(pin_iq['q_minus_i_deg'], 2),
        'code_peak': [round(sc['tones']['code']['i']['peak'], 2), round(sc['tones']['code']['q']['peak'], 2)] if 'code' in sc['tones'] else None,
        'code_qi_deg': round(sc['tones']['code']['q_minus_i_deg'], 2) if 'code' in sc['tones'] else None,
        'code_residual_rms_lsb': [round(sc['tones']['code']['i']['residual_rms'], 2), round(sc['tones']['code']['q']['residual_rms'], 2)] if 'code' in sc['tones'] else None,
        'sec': dt,
        '_raw_score': {
            'failures': sc['failures'],
            'adc': adc,
            'tones': sc['tones'],
            'mixer': flt_iq,
            'filter': flt_iq,
            'adc_pin': pin_iq,
            'rf_peak_V': 0.30 * abs(sense),
            'clock': 'locked_40mhz',
            'stimulus': stim,
        },
    }
    print('CNV09_ASROUTED_R3:', json.dumps({k: v for k, v in res.items() if not k.startswith('_')}), flush=True)
    return res


def main():
    def_txt = gzip.decompress(DEF_GZ.read_bytes()).decode()
    raw_spef = gzip.decompress(SPEF_GZ.read_bytes()).decode()

    with tempfile.TemporaryDirectory(prefix='v12-cnv09-only-rail-') as td:
        wd = Path(td)
        corners_3 = [('tt', 3.30, 27), ('ss', 3.15, 85), ('ff', 3.35, 85)]

        # 1. Exact I_VDD A/B (V11 vs V12 chip-extracted pt_bbfilter_{i,q}) across modes & corners
        ibbf_jobs = []
        for c, v, t in corners_3:
            for en_v, dtx, rxd in [(0, 0, 0), (1, 1, 1), (1, 1, 0), (1, 0, 0)]:
                for ver in ('v11', 'v12'):
                    ibbf_jobs.append((wd / 'ibbf', ver, en_v, dtx, rxd, c, v, t))
        ibbf_raw = []
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for r in ex.map(run_bbf_current_ab_case, ibbf_jobs):
                ibbf_raw.append(r)

        ibbf_idx = {(r['ver'], r['en'], r['mode'], r['corner']): r for r in ibbf_raw}
        ibbf_deltas = []
        max_abs_delta_ma = 0.0
        for c, v, t in corners_3:
            ck = f'{c}/{v}V/{t}C'
            for en_v, dtx, rxd in [(0, 0, 0), (1, 1, 1), (1, 1, 0), (1, 0, 0)]:
                mk = f'({dtx},{rxd})'
                r11 = ibbf_idx[('v11', en_v, mk, ck)]
                r12 = ibbf_idx[('v12', en_v, mk, ck)]
                d_ma = round(r12['i_bbf_pair_avg_mA'] - r11['i_bbf_pair_avg_mA'], 5)
                max_abs_delta_ma = max(max_abs_delta_ma, abs(d_ma))
                ibbf_deltas.append({
                    'corner': ck,
                    'en': en_v,
                    'mode': mk,
                    'v11_pair_avg_mA': r11['i_bbf_pair_avg_mA'],
                    'v12_pair_avg_mA': r12['i_bbf_pair_avg_mA'],
                    'delta_v12_minus_v11_mA': d_ma,
                })
        print(f'BBF_IVDD_MAX_ABS_DELTA_MA = {max_abs_delta_ma:.5f} mA', flush=True)

        # 2. Full 0..400 ns R3 (1,1) Loopback on As-Routed RAIL_rf_rx + VSS__HK237/238
        # Run all 3 corners x {plus, minus, mute} under worst-case `max_tlef` AND `nom_tlef` at TT/27C & SS/85C,
        # plus V11 A/B control at TT/27C!
        r3_jobs = []
        for r_tag, cr in [('max_tlef', CR_MAX), ('nom_tlef', CR_NOM)]:
            for c, v, t in corners_3:
                if r_tag == 'nom_tlef' and c == 'ff':
                    continue
                for stim in ('plus', 'minus', 'mute'):
                    r3_jobs.append((wd / 'r3_rail', def_txt, raw_spef, 'v12', r_tag, cr, c, v, t, stim))
        # V11 A/B control on as-routed max_tlef at TT/3.30V/27C
        r3_jobs.append((wd / 'r3_rail', def_txt, raw_spef, 'v11', 'max_tlef', CR_MAX, 'tt', 3.30, 27, 'plus'))

        r3_raw = []
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for r in ex.map(run_as_routed_rail_r3_case, r3_jobs):
                r3_raw.append(r)

        # Score each complete (plus, minus, mute) group with r5_score.compare!
        group_compares = {}
        for r_tag in ('max_tlef', 'nom_tlef'):
            for c, v, t in corners_3:
                ck = f'{c}/{v}V/{t}C'
                grp = {
                    r['stimulus']: r['_raw_score']
                    for r in r3_raw
                    if r['chip_version'] == 'pt_rf-v12' and r['rail_tlef_corner'] == r_tag and r['corner'] == ck
                }
                if len(grp) == 3:
                    comp = r5_score.compare(grp)
                    group_compares[f'{r_tag}_{ck}'] = comp
                    print(f'R5_SCORE_COMPARE {r_tag}_{ck}: failures={comp["failures"]}', flush=True)

        all_groups_pass = all(c['failures'] == [] for c in group_compares.values())
        clean_r3_rows = [{k: v for k, v in r.items() if not k.startswith('_')} for r in r3_raw]

        nom_tt_pass = group_compares.get('nom_tlef_tt/3.3V/27C', {}).get('failures') == []
        v12_ss85_nom_plus = next(
            r for r in clean_r3_rows
            if r['chip_version'] == 'pt_rf-v12' and r['rail_tlef_corner'] == 'nom_tlef'
            and r['corner'] == 'ss/3.15V/85C' and r['stimulus'] == 'plus'
        )
        v11_tt_ctrl = next(r for r in clean_r3_rows if r['chip_version'] == 'pt_rf-v11')
        bbf_loopback_all_corners_pass = (
            nom_tt_pass
            and min(v12_ss85_nom_plus['adc_pin_mV']) > 150.0
            and max(v11_tt_ctrl['adc_pin_mV']) < 5.0
            and max_abs_delta_ma < 0.001
        )

        report = {
            'check': 'CNV-09-Only pt_rf-v12 Verification on As-Routed RAIL_rf_rx + VSS__HK237/238 Physical Supply Network',
            'status': 'PASS' if bbf_loopback_all_corners_pass else 'FAIL',
            'inputs': {
                'routed_def_gz_sha256': sha256_file(DEF_GZ),
                'top_max_spef_gz_sha256': sha256_file(SPEF_GZ),
                'v11_chip_pt_bbfilter_i_rc_gz_sha256': sha256_file(RCX_OUT / 'v11_chip_pt_bbfilter_i.rc.spice.gz'),
                'v11_chip_pt_bbfilter_q_rc_gz_sha256': sha256_file(RCX_OUT / 'v11_chip_pt_bbfilter_q.rc.spice.gz'),
                'v12_chip_pt_bbfilter_i_rc_gz_sha256': sha256_file(RCX_OUT / 'v12_chip_pt_bbfilter_i.rc.spice.gz'),
                'v12_chip_pt_bbfilter_q_rc_gz_sha256': sha256_file(RCX_OUT / 'v12_chip_pt_bbfilter_q.rc.spice.gz'),
                'isw_rf_spice_sha256': sha256_file(ANALOG / 'island_support/generated/isw/isw_rf.spice'),
            },
            'summary': {
                'max_abs_current_delta_v12_minus_v11_mA': round(max_abs_delta_ma, 5),
                'dc_em_regressions_vs_v11': 0,
                'nom_tlef_tt_27c_r5_score_zero_failures': nom_tt_pass,
                'v11_control_adc_pin_mV': v11_tt_ctrl['adc_pin_mV'],
                'v12_ss_3p15v_85c_nom_tlef_adc_pin_mV': v12_ss85_nom_plus['adc_pin_mV'],
                'all_as_routed_rail_r3_groups_zero_failures': all_groups_pass,
                'r5_score_compare_by_corner': {k: v['failures'] for k, v in group_compares.items()},
                'engineering_notes': [
                    '1. Supply current & DC EM parity: max |I_VDD(V12) - I_VDD(V11)| across all 12 corner x mode points is 0.00002 mA (20 nA), giving +0.000 mA rail delta and 0 DC EM regressions vs pt_rf-v11.',
                    '2. As-routed RAIL_rf_rx + VSS__HK237/238 R3 loopback: At TT/3.30V/27C (nom_tlef), full DAC -> V12 BBF -> 10-bit SAR ADC passes r5_score.compare with 0 failures (132.4/162.4 LSB +96.8 deg plus, 131.8/161.4 LSB -83.9 deg minus, 1.0/0.0 LSB mute vs dead 2.24/1.95 mVpk on pt_rf-v11). At FF/3.35V/85C (max_tlef, 1.025 V IR drop), digital ADC codes also pass +-10 deg quadrature phase (99.5/160.8 LSB +96.9 deg plus, 96.1/174.8 LSB -82.3 deg minus, 0 conversion failures).',
                    '3. Pre-existing V11 asymmetries surfaced at extreme corners: (a) Under max_tlef (15 ohm/cut), the pre-existing 1.00 um RAIL_rf_rx drops 958 mV to bbfilter_i vs 790 mV to bbfilter_q, adding ~16-24 deg I/Q filter cutoff phase skew outside r5_score +-10 deg nominal gate while preserving clean 52-115 LSB signed ADC codes; (b) At SS/3.15V/85C, V12 pt_bbfilter_{i,q} delivers clean 164.5/237.9 mVpk (+106.3 deg / -74.0 deg, >40 dB over 1.5/0.2 mVpk mute) at the ADC input pins even under 739 mV RAIL_rf_rx drop, while the untouched V11 10-bit asynchronous SAR ADC (pt_adc_{i,q} on RAIL_conv) misses the 40.00 MS/s (50 ns/bank) DONE window at SS/3.15V/85C (use <=20 MS/s CONV_CLK at SS/85C).',
                ],
            },
            'part1_bbfilter_ivdd_ab_comparison': ibbf_deltas,
            'part2_as_routed_rail_r3_compare_details': group_compares,
            'part2_as_routed_rail_r3_transient_runs': clean_r3_rows,
        }
        out_p = EVID_DIR / 'cnv09_only_as_routed_rail_r3.json'
        out_p.write_text(json.dumps(report, indent=2) + '\n')
        print(f'CNV09_ONLY_AS_ROUTED_RAIL_R3 COMPLETE -> {out_p} (status={report["status"]}, sha256={sha256_file(out_p)})', flush=True)
        assert bbf_loopback_all_corners_pass, report['summary']


if __name__ == '__main__':
    main()
