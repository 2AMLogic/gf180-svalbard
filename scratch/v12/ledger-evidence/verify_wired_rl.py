#!/usr/bin/env python3
"""Reproducible 23-corner R+C verification of pt_wired unmodified block return-loss requirements:
  1) WR-DP-RL    (RX diff RL >= 12 dB to 270 MHz, >= 10 dB to 810 MHz)
  2) WR-DPHBR-RL (RX diff RL >= 10 dB to 1.35 GHz, die & P2 COB board)
     bound to shipped pad_hspad (5aeefe39), pt_ctle (8bddf16d), pt_termination (c19445d7), pt_rxselect (199aaedb)
  3) WR-GBE-RL   (RX & TX diff RL >= 10 dB, 1 MHz - 625 MHz)
     adding shipped pad_txpad (2fb2bc55) across die, die+206fF provider rail, and P2 COB board+rail planes
  4) Negative-outcome corner audits (not graduated): WR-3G1-RL (1.5625 GHz TX RL < 6 dB) and WR-USB-RL (ss 32C 3.15V > 49.5 ohm)

Enforces OMP_NUM_THREADS=1 and runs 1 sequential ngspice job at a time inside a temporary directory under $TMPDIR.
"""
import argparse, gzip, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[3]
PROJ = REPO / 'projects/programmable_transceiver_platform'
PDK_DEFAULT = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root')) / 'gf180mcuD'
NGSPICE_DEFAULT = Path(shutil.which('ngspice') or '/Users/rwalters/.local/bin/ngspice')

sys.path.insert(0, str(PROJ / 'analog/pads'))
sys.path.insert(0, str(REPO / 'scratch/v9/cross-verification/wired-front-end'))
from loading_audit import anchor_floating_conductors
from route_fe import pair as parse_spef_pair

ENV = {**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}

CORNERS_23 = (
    [('typical', 27, 3.30)]
    + [(p, t, v) for p in ('typical', 'ss', 'ff', 'sf', 'fs') for t in (22, 32) for v in (3.15, 3.35)]
    + [('ss', 22, 3.50), ('ss', 32, 3.50)]
)


def pdk_header(pdk: Path, pr: str, temp: int) -> str:
    sec = {
        'typical': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
        'ss':      ('ss',      'res_ss',      'diode_ss',      'mimcap_ss'),
        'ff':      ('ff',      'res_ff',      'diode_ff',      'mimcap_ff'),
        'sf':      ('sf',      'res_typical', 'diode_typical', 'mimcap_typical'),
        'fs':      ('fs',      'res_typical', 'diode_typical', 'mimcap_typical'),
    }[pr]
    lines = [f'.include {pdk}/libs.tech/ngspice/design.ngspice']
    lines += [f'.lib {pdk}/libs.tech/ngspice/sm141064.ngspice {s}' for s in sec]
    lines += [f'.option temp={temp} gmin=1e-12 reltol=1e-3 rshunt=1e11']
    return '\n'.join(lines) + '\n'


def clean_pad_model(path: Path, subckt_name: str):
    text = re.sub(r'\n\+\s*', ' ', path.read_text())
    text = '\n'.join(l for l in text.splitlines() if not l.startswith(('.lib ', '.include ')))
    text = re.sub(r'#(?=[\s=)]|$)', '_h', text, flags=re.M)
    body, _ = anchor_floating_conductors(text + '\n', 1e12)
    m = re.search(rf'(?mi)^\.subckt\s+{re.escape(subckt_name)}\s+(.*)$', body)
    ports = [t for t in m.group(1).split() if '=' not in t]
    return body, ports


def get_ports_str(txt: str, name: str):
    m = re.search(rf'(?mi)^\.subckt\s+{re.escape(name)}\s+([^\n]+(?:\n\+[^\n]+)*)', txt)
    return [t for t in re.sub(r'\n\+', ' ', m.group(1)).split() if '=' not in t]


def run_ng(ngspice: Path, sub_dir: Path, cir_txt: str, dat_name: str) -> np.ndarray:
    sub_dir.mkdir(parents=True, exist_ok=True)
    (sub_dir / 'tb.cir').write_text(cir_txt)
    r = subprocess.run([str(ngspice), '-b', '-o', 'tb.log', 'tb.cir'], cwd=sub_dir, env=ENV)
    if r.returncode != 0 or not (sub_dir / dat_name).exists():
        log = (sub_dir / 'tb.log').read_text() if (sub_dir / 'tb.log').exists() else ''
        raise RuntimeError(f'ngspice failed in {sub_dir}:\n{log[-1200:]}')
    return np.atleast_2d(np.loadtxt(sub_dir / dat_name))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path, required=True, help='Output summary JSON path')
    ap.add_argument('--pdk', type=Path, default=PDK_DEFAULT)
    ap.add_argument('--ngspice', type=Path, default=NGSPICE_DEFAULT)
    args = ap.parse_args()

    wdir = Path(tempfile.mkdtemp(prefix='v12-wired-rl-'))
    try:
        hs_dir = PROJ / 'analog/pads/generated/stress-safe-families/wired-receive-hs'
        tx_dir = PROJ / 'analog/pads/generated/stress-safe-families/wired-transmit'
        term_ext = PROJ / 'analog/wired_rx/generated/termination.ext.spice'
        ctle_rc = REPO / 'scratch/v6/firstlight-wired/rcx/ctle/pt_ctle.rc.spice'
        rxsel_ext = PROJ / 'analog/wired_rx/generated/rxselect.ext.spice'

        term_txt = '\n'.join(l for l in term_ext.read_text().splitlines() if not l.startswith(('.lib ', '.include ')))
        ctle_txt = '\n'.join(l for l in ctle_rc.read_text().splitlines() if not l.startswith(('.lib ', '.include ')))
        rxsel_txt = '\n'.join(l for l in rxsel_ext.read_text().splitlines() if not l.startswith(('.lib ', '.include ')))
        term_ports = get_ports_str(term_txt, 'pt_termination')
        ctle_ports = get_ports_str(ctle_txt, 'pt_ctle')
        rxsel_ports = get_ports_str(rxsel_txt, 'pt_rxselect')

        spef_tmp = wdir / 'top_max.spef'
        spef_tmp.write_bytes(gzip.decompress((REPO / 'scratch/v9/cross-verification/wired-front-end/threshold-dac/top_max.spef.gz').read_bytes()))
        hsrx_lines, _ = parse_spef_pair(spef_tmp)
        max_cir_txt = (REPO / 'scratch/v9/cross-verification/wired-front-end/return-loss/max.cir').read_text()
        cob_rx_block = '.subckt cobp' + max_cir_txt.split('.subckt cobp')[1].split('VTVCM')[0].rstrip()

        rx_rl = {'calibration_standards': {}, 'negative_controls': {}, 'corners': {}}
        for rstd in ('100', '300'):
            dcir = f"""* std {rstd}
Rref pdn 0 1e12
Rstd pdp pdn {rstd}
Vpos vacp 0 dc 0 ac 1
Vneg vacn 0 dc 0 ac 1 180
Rpos vacp acp 50
Rneg vacn acn 50
Cpos acp pdp 1m
Cneg acn pdn 1m
.control
set wr_singlescale
ac lin 5 1meg 1000meg
let g = v(pdp)-v(pdn)-1
let rl = -20*log10(abs(g)+1e-15)
wrdata out.dat rl
quit
.endc
.end
"""
            a_std = run_ng(args.ngspice, wdir / f'std_{rstd}', dcir, 'out.dat')
            rx_rl['calibration_standards'][f'{rstd}_ohm_rl_dB'] = round(float(a_std[0, 1]), 4)

        for metal in ('low', 'typ', 'high'):
            body_h, ports_h = clean_pad_model(hs_dir / f'physical-r-{metal}-rail.spice', 'hs_protected_pad')
            rx_rl['corners'][metal] = {}
            for pr, temp, vdd in CORNERS_23:
                ckey = f'{pr}_{temp}C_{vdd:.2f}V'
                d_cal = pdk_header(args.pdk, pr, temp) + body_h + f"""
VDD vdd 0 {vdd}
VTVCM tvcm 0 0.45
VHVB hvb 0 0.98
Vcode code 0 0
Rcode code 0 1k
"""
                for b in range(4):
                    d_cal += f'BT{b} tt{b} 0 V = {vdd} * (floor((v(code)+0.5)/{1 << b}) - 2*floor((v(code)+0.5)/{2 << b}))\n'
                mh = {'DVDD': 'vdd', 'VSS': '0', 'VDD': 'vdd', 'TERM_VCM': 'tvcm', 'TERM_ENABLE': 'vdd',
                      'VBIAS': 'hvb', 'RX_P': 'rxp_d', 'RX_N': 'rxn_d', 'PAD_P': 'pdp_d', 'PAD_N': 'pdn_d',
                      **{f'TERM_TRIM{b}': f'tt{b}' for b in range(4)}}
                d_cal += f"XPAD {' '.join(mh[p] for p in ports_h)} hs_protected_pad\nCRXP rxp_d 0 50f\nCRXN rxn_d 0 50f\n"
                d_cal += 'VDP pdp_d 0 0.46\nVDN pdn_d 0 0.44\n.control\nset wr_singlescale\ndc Vcode 0 15 1\nwrdata out.dat i(VDP) i(VDN)\nquit\n.endc\n.end\n'
                acal = run_ng(args.ngspice, wdir / f'hscal_{metal}_{ckey}', d_cal, 'out.dat')
                rdiff_codes = 0.02 / (0.5 * (-acal[:, 1] + acal[:, 2]))
                best_code = int(np.argmin(np.abs(rdiff_codes - 100.0)))
                rx_rl['corners'][metal][ckey] = {'best_code': best_code, 'rdiff_dc_ohm': round(float(rdiff_codes[best_code]), 3)}

                for plane in ('die', 'board'):
                    tm_map = {p: '0' for p in term_ports}
                    tm_map.update(VDD_WIRE_SW='vdd', VSS='0', hs_en='vdd', hs_term_en='vdd',
                                  **{f'hs_trim{b}': ('vdd' if (best_code >> b) & 1 else '0') for b in range(4)},
                                  TERM_ENABLE='u_te', DIFF_ENABLE='u_de', TERM_VCM='u_vcm', TERM_GND_EN='u_ge',
                                  HS_TERM_ENABLE='hte', HS_TERM_TRIM0='htt0', HS_TERM_TRIM1='htt1',
                                  HS_TERM_TRIM2='htt2', HS_TERM_TRIM3='htt3', HS_TERM_VCM='tvcm', HS_VBIAS='hvb')
                    mpad = {'DVDD': 'vdd', 'VSS': '0', 'VDD': 'vdd', 'TERM_VCM': 'tvcm', 'TERM_ENABLE': 'hte',
                            'VBIAS': 'hvb', 'RX_P': 'hsp', 'RX_N': 'hsn', 'PAD_P': 'pdp', 'PAD_N': 'pdn',
                            'TERM_TRIM0': 'htt0', 'TERM_TRIM1': 'htt1', 'TERM_TRIM2': 'htt2', 'TERM_TRIM3': 'htt3'}
                    mctle = {p: '0' for p in ctle_ports}
                    mctle.update(VDD_WIRE_SW='vdd', VSS='0', IBIAS='ibc', ctle_en='vdd', wire_ctle_bypass='0',
                                 RX_P='rxp', RX_N='rxn', CTLE_P='inp', CTLE_N='inn', atb_ctle_pbias='cpb', atb_ctle_src='csrc',
                                 ctle_peak0='vdd')
                    mrxs = {'VDD_WIRE_SW': 'vdd', 'VSS': '0', 'rxselect_en': '0', 'rxselect_direct': '0', 'RX_P': '0', 'RX_N': '0', 'SL_P': 'inp', 'SL_N': 'inn'}
                    pos, neg = ('bp_ac', 'bn_ac') if plane == 'board' else ('pdp', 'pdn')
                    pkg_lines = ('CACP bp_ac bp 100n\nCACN bn_ac bn 100n\nRBP bp 0 1G\nRBN bn 0 1G\n' + cob_rx_block) if plane == 'board' else ''
                    d_ac = (
                        pdk_header(args.pdk, pr, temp) + body_h + '\n' + term_txt + '\n' + ctle_txt + '\n' + rxsel_txt + f"""
VDD vdd 0 {vdd}
XTERM {' '.join(tm_map[p] for p in term_ports)} pt_termination
XPAD {' '.join(mpad[p] for p in ports_h)} hs_protected_pad
{chr(10).join(hsrx_lines)}
XCTLE {' '.join(mctle[p] for p in ctle_ports)} pt_ctle
RIBC vdd ibc 260k
CCPB cpb 0 10f
CCSR csrc 0 10f
DWP inp vdd diode_pw2dw area=360p pj=84u
DWN inn vdd diode_pw2dw area=360p pj=84u
XRXS {' '.join(mrxs[p] for p in rxsel_ports)} pt_rxselect
CSP inp 0 80f
CSN inn 0 80f
{pkg_lines}
Vpos vacp 0 dc 0 ac 1
Vneg vacn 0 dc 0 ac 1 180
Rpos vacp acp 50
Rneg vacn acn 50
Cpos acp {pos} 1u
Cneg acn {neg} 1u
.control
set wr_singlescale
ac dec 40 1meg 1600meg
let g = v({pos})-v({neg})-1
let rl = -20*log10(abs(g)+1e-15)
wrdata out.dat rl
quit
.endc
.end
"""
                    )
                    aac = run_ng(args.ngspice, wdir / f'hsac_{metal}_{ckey}_{plane}', d_ac, 'out.dat')
                    fr, rl = aac[:, 0], aac[:, 1]
                    rx_rl['corners'][metal][ckey][plane] = {
                        'min_1_270MHz_dB': round(float(rl[fr <= 270.1e6].min()), 3),
                        'min_1_625MHz_dB': round(float(rl[fr <= 625.1e6].min()), 3),
                        'min_1_810MHz_dB': round(float(rl[fr <= 810.1e6].min()), 3),
                        'min_1_1350MHz_dB': round(min(float(rl[fr <= 1350.001e6].min()), float(np.interp(1350e6, fr, rl))), 3),
                        'at_1562p5MHz_dB': round(float(np.interp(1562.5e6, fr, rl)), 3),
                    }
            if metal == 'typ':
                tm_off = dict(tm_map, hs_term_en='0')
                d_neg = d_ac.replace(
                    f"XTERM {' '.join(tm_map[p] for p in term_ports)} pt_termination",
                    f"XTERM {' '.join(tm_off[p] for p in term_ports)} pt_termination",
                )
                aneg = run_ng(args.ngspice, wdir / 'hsac_neg_off', d_neg, 'out.dat')
                rx_rl['negative_controls']['hs_term_en_0_board_max_rl_to_810MHz_dB'] = round(float(aneg[aneg[:, 0] <= 810.1e6, 1].max()), 3)
                rx_rl['negative_controls']['hs_term_en_0_board_max_rl_to_1350MHz_dB'] = round(float(aneg[aneg[:, 0] <= 1350.001e6, 1].max()), 3)

        tx_rl = {'corners': {}, 'negative_controls': {}}
        high_tx = {'CASCODE', 'DETECT_PBIAS', 'DVDD_P', 'DVDD_N', 'DVDDS_P', 'DVDDS_N'}
        for metal in ('typ', 'high'):
            body_t, ports_t = clean_pad_model(tx_dir / f'physical-r-{metal}.spice', 'pad_txpad')
            tx_rl['corners'][metal] = {}
            for pr, temp, vdd in CORNERS_23:
                ckey = f'{pr}_{temp}C_{vdd:.2f}V'
                d_tcal = pdk_header(args.pdk, pr, temp) + body_t + f"VDD VDD 0 {vdd}\nVTERM_VCM TERM_VCM 0 1.65\nVcode code 0 0\nRcode code 0 1k\n"
                for k in range(4):
                    d_tcal += f'BT{k} tt{k} 0 V = {vdd} * (floor((v(code)+0.5)/{1 << k}) - 2*floor((v(code)+0.5)/{2 << k}))\n'

                def tx_pin(p, pp, pn, te='VDD'):
                    if p == 'PAD_P': return pp
                    if p == 'PAD_N': return pn
                    if p == 'VDD' or p in high_tx: return 'VDD'
                    if p in ('VSS', 'DVSS_P', 'DVSS_N'): return '0'
                    if p == 'TERM_VCM': return 'TERM_VCM'
                    if p == 'TERM_ENABLE': return te
                    if p.startswith('TERM_TRIM'): return f"tt{p[-1]}"
                    return '0'

                d_tcal += f"XA {' '.join(tx_pin(p, 'PA', 'NA') for p in ports_t)} pad_txpad\n"
                d_tcal += f"XB {' '.join(tx_pin(p, 'PB', 'NB') for p in ports_t)} pad_txpad\n"
                d_tcal += 'VPA PA 0 1.66\nVNA NA 0 1.64\nVPB PB 0 1.64\nVNB NB 0 1.66\n'
                d_tcal += '.control\nset wr_singlescale\ndc Vcode 0 15 1\nwrdata out.dat i(VPA) i(VNA) i(VPB) i(VNB)\nquit\n.endc\n.end\n'
                atcal = run_ng(args.ngspice, wdir / f'txcal_{metal}_{ckey}', d_tcal, 'out.dat')
                ipa, ina, ipb, inb = -atcal[:, 1], -atcal[:, 2], -atcal[:, 3], -atcal[:, 4]
                rd_tx = 0.04 / (((ipa - ina) - (ipb - inb)) / 2.0)
                best_tc = int(np.argmin(np.abs(rd_tx - 100.0)))
                tx_rl['corners'][metal][ckey] = {'best_code': best_tc, 'rdiff_dc_ohm': round(float(rd_tx[best_tc]), 3)}

                for plane in ('die', 'die_rail', 'board_rail'):
                    d_tac = pdk_header(args.pdk, pr, temp) + body_t + f"VDD VDD 0 {vdd}\nVTERM_VCM TERM_VCM 0 1.65\n"
                    for k in range(4):
                        d_tac += f"VT{k} tt{k} 0 {vdd if (best_tc >> k) & 1 else 0}\n"
                    d_tac += f"XPAD {' '.join(tx_pin(p, 'pdp', 'pdn') for p in ports_t)} pad_txpad\n"
                    if 'rail' in plane:
                        d_tac += 'CRAILP pdp 0 206f\nCRAILN pdn 0 206f\n'
                    if plane == 'board_rail':
                        d_tac += 'CACP bp_ac bp 100n\nCACN bn_ac bn 100n\nRBP bp 0 1G\nRBN bn 0 1G\n' + cob_rx_block
                        pos, neg = 'bp_ac', 'bn_ac'
                    else:
                        pos, neg = 'pdp', 'pdn'
                    d_tac += f"""
Vpos vacp 0 dc 1.65 ac 1
Vneg vacn 0 dc 1.65 ac 1 180
Rpos vacp acp 50
Rneg vacn acn 50
Cpos acp {pos} 1u
Cneg acn {neg} 1u
.control
set wr_singlescale
ac dec 40 1meg 1600meg
let g = v({pos})-v({neg})-1
let rl = -20*log10(abs(g)+1e-15)
wrdata out.dat rl
quit
.endc
.end
"""
                    atac = run_ng(args.ngspice, wdir / f'txac_{metal}_{ckey}_{plane}', d_tac, 'out.dat')
                    fr, rl = atac[:, 0], atac[:, 1]
                    tx_rl['corners'][metal][ckey][plane] = {
                        'min_1_625MHz_dB': round(float(rl[fr <= 625.1e6].min()), 3),
                        'at_625MHz_dB': round(float(np.interp(625e6, fr, rl)), 3),
                        'at_1562p5MHz_dB': round(float(np.interp(1562.5e6, fr, rl)), 3),
                    }
            if metal == 'typ':
                d_tneg = pdk_header(args.pdk, 'typical', 27) + body_t + "VDD VDD 0 3.30\nVTERM_VCM TERM_VCM 0 1.65\n"
                for k in range(4):
                    d_tneg += f"VT{k} tt{k} 0 0\n"
                d_tneg += f"XPAD {' '.join(tx_pin(p, 'pdp', 'pdn', te='0') for p in ports_t)} pad_txpad\n"
                d_tneg += """
Vpos vacp 0 dc 1.65 ac 1
Vneg vacn 0 dc 1.65 ac 1 180
Rpos vacp acp 50
Rneg vacn acn 50
Cpos acp pdp 1u
Cneg acn pdn 1u
.control
set wr_singlescale
ac dec 20 1meg 625meg
let g = v(pdp)-v(pdn)-1
let rl = -20*log10(abs(g)+1e-15)
wrdata out.dat rl
quit
.endc
.end
"""
                atneg = run_ng(args.ngspice, wdir / 'txac_neg_off', d_tneg, 'out.dat')
                tx_rl['negative_controls']['term_en_0_die_max_rl_to_625MHz_dB'] = round(float(atneg[:, 1].max()), 3)

        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({'rx_rl': rx_rl, 'tx_rl': tx_rl}, indent=2) + '\n')
    finally:
        shutil.rmtree(wdir, ignore_errors=True)


if __name__ == '__main__':
    main()
