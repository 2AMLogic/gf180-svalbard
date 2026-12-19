#!/usr/bin/env python3
"""Transistor-level SPICE audit of normal-RX RAIL_rf_rx droop, I/Q phase skew,
register load-reduction settings, and bbfilter_{i,q}.trim.cut calibration range on pt_rf-v12."""
from __future__ import annotations
import concurrent.futures
import gzip
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
REPO = HERE.parents[4]
PDK = os.environ.get('PDK_NGSPICE', str(Path.home() / 'pdks/pdk-root/gf180mcuD/libs.tech/ngspice'))
if not Path(PDK, 'sm141064.ngspice').is_file():
    for cand in (str(Path.home() / 'pdks/gf180mcuD/libs.tech/ngspice'), '/foss/pdks/gf180mcuD/libs.tech/ngspice'):
        if Path(cand, 'sm141064.ngspice').is_file():
            PDK = cand
            break
NGSPICE = str(Path.home() / 'pdks/tools/ngspice/bin/ngspice')
if not Path(NGSPICE).is_file():
    NGSPICE = shutil.which('ngspice') or str(Path.home() / '.local/bin/ngspice')

TRUNKS_JSON = REPO / 'docs/reviews/evidence/v14_rf_verification/rf_v14_trunks_ir_drop_and_dc_em_audit.json'
RCX_V12 = REPO / 'docs/reviews/evidence/v12_rf_verification/chip_extracted_rcx'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'
OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'

CORNER_MAP = {
    'tt': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
    'ff': ('ff', 'res_ff', 'diode_ff', 'mimcap_ff'),
    'ss': ('ss', 'res_ss', 'diode_ss', 'mimcap_ss'),
}


def load_rails() -> dict:
    d = json.loads(TRUNKS_JSON.read_text())['detailed_3d_network_solutions']
    nets = {}
    for ver in ('v12', 'v14'):
        nets[ver] = {}
        for tlef in ('nom_tlef', 'max_tlef'):
            nets[ver][tlef] = {
                'rail': d[ver][tlef]['RAIL_rf_rx']['exact_schur_spice_network'].replace('Rfv_', 'Rrx_fv_'),
                'vss': d[ver][tlef]['VSS_HK235_to_HK238']['exact_schur_spice_network'].replace('Rfv_', 'Rvss_fv_'),
            }
    return nets


def extract_lna_subckts() -> str:
    """Extract pt_lna_ind + pt_lna_deg + passive matching networks from contact.spice."""
    txt = (OLD / 'distributed/matched-max/contact.spice').read_text()
    # Extract pt_lna_ind from lna_extpr.spice.gz (already inside lna_extpr.spice.gz!)
    lna_sp = gzip.decompress((V10 / 'models/lna_extpr.spice.gz').read_bytes()).decode()
    # Also grab lines 775..830 from contact.spice for pt_lna_deg and tank/deg parasitics
    lines = txt.splitlines()
    deg_and_passives = []
    in_deg = False
    for ln in lines:
        if ln.startswith('.subckt pt_lna_deg'):
            in_deg = True
        if in_deg:
            deg_and_passives.append(ln)
            if ln.startswith('.ends pt_lna_deg'):
                in_deg = False
        elif ln.startswith(('R_LNA_', 'Ca_LNA_', 'Cb_LNA_', 'Xtank', 'Xdeg', 'R_RF_RX_', 'Ca_RF_RX_', 'Cb_RF_RX_', 'R_RFA_', 'Ca_RFA_', 'Cb_RFA_')):
            deg_and_passives.append(ln)
    return lna_sp, '\n'.join(deg_and_passives)


def make_bbf_controls(vdd: float, cut_i: int = 8, cut_q: int = 8, qt_i: int = 6, qt_q: int = 6,
                      byp_s1: int = 0, byp_s23: int = 0, rx_direct: int = 0, dir_tx: int = 0,
                      ibias_ua: float = 10.0) -> str:
    out = [
        f'Vfc0 c_bbfilter_byp_s1 0 {vdd if byp_s1 else 0}',
        f'Vfc1 c_bbfilter_byp_s23 0 {vdd if byp_s23 else 0}',
        f'Vfc2 c_bbfilter_dir_tx 0 {vdd if dir_tx else 0}',
        f'Vfc19 c_bbfilter_i_en 0 {vdd}',
        f'Vfc51 c_bbfilter_q_en 0 {vdd}',
        f'Vfc32 c_bbfilter_inj 0 0',
        f'Vfc33 c_bbfilter_obs_sel[0] 0 0',
        f'Vfc34 c_bbfilter_obs_sel[1] 0 0',
        f'Vfc64 c_bbfilter_rx_direct 0 {vdd if rx_direct else 0}',
        f'Vfc65 island_off[1] 0 0',
    ]
    for b in range(7):
        out.append(f'Vfci_cut{b} c_bbfilter_i_cut[{b}] 0 {vdd if (cut_i >> b) & 1 else 0}')
        out.append(f'Vfcq_cut{b} c_bbfilter_q_cut[{b}] 0 {vdd if (cut_q >> b) & 1 else 0}')
    for b in range(9):
        out.append(f'Vfci_dcf{b} c_bbfilter_i_dcf[{b}] 0 0')
        out.append(f'Vfcq_dcf{b} c_bbfilter_q_dcf[{b}] 0 0')
    # gain=4 (0 dB PGA: bit 2 = 1)
    for b in range(6):
        val = vdd if b == 2 else 0
        out.append(f'Vfci_g{b} c_bbfilter_i_gain[{b}] 0 {val}')
        out.append(f'Vfcq_g{b} c_bbfilter_q_gain[{b}] 0 {val}')
    for b in range(2):
        out.append(f'Vfci_gc{b} c_bbfilter_i_gainc[{b}] 0 0')
        out.append(f'Vfcq_gc{b} c_bbfilter_q_gainc[{b}] 0 0')
    for b in range(4):
        out.append(f'Vfci_qt{b} c_bbfilter_i_qt[{b}] 0 {vdd if (qt_i >> b) & 1 else 0}')
        out.append(f'Vfcq_qt{b} c_bbfilter_q_qt[{b}] 0 {vdd if (qt_q >> b) & 1 else 0}')
    out.append(f'Ifbias_i VDD_cbias_src BIAS_bbfilter_i {ibias_ua}u')
    out.append(f'Ifbias_q VDD_cbias_src BIAS_bbfilter_q {ibias_ua}u')
    return '\n'.join(out)


def raw_to_nodeset(raw_path: Path) -> str:
    """Convert final timepoint of an ASCII ngspice raw file into .nodeset lines for all top/subckt voltage nodes."""
    lines = raw_path.read_text().splitlines()
    vars_list = []
    in_vars = False
    val_start = 0
    for idx, ln in enumerate(lines):
        if ln.startswith('Variables:'):
            in_vars = True
            continue
        if ln.startswith('Values:'):
            val_start = idx + 1
            break
        if in_vars and ln.strip():
            parts = ln.strip().split()
            vars_list.append((parts[1], parts[2]))
    n_vars = len(vars_list)
    blocks = []
    cur = []
    for ln in lines[val_start:]:
        if not ln.strip():
            if len(cur) == n_vars:
                blocks.append(cur)
            cur = []
            continue
        toks = ln.strip().split()
        cur.append(toks[-1])
    if len(cur) == n_vars:
        blocks.append(cur)
    last = blocks[-1]
    ns = []
    for (vname, vtype), val in zip(vars_list, last):
        if vtype == 'voltage' and vname.startswith('v(') and vname.endswith(')') and '#' not in vname:
            ns.append(f'.nodeset {vname}={val}')
    return '\n'.join(ns)


def run_ac_case(job: dict) -> dict:
    """Run exact DC operating point + AC sweep (100 kHz .. 30 MHz) of normal RX baseband path
    with ALL active macros (pt_lna, pt_rxmix_{i,q}, pt_bbfilter_{i,q}) on the 3D physical RAIL_rf_rx + VSS network."""
    wd_root: Path = job['wd']
    rails = job['rails']
    lna_sp, lna_passives = job['lna_data']
    tag = job['tag']
    cache_file = wd_root / f'{tag}.result.json'
    if cache_file.is_file():
        return json.loads(cache_file.read_text())
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)

    ver = job.get('rail_ver', 'v12')
    tlef = job['tlef']
    corner = job['corner']
    vdd = job['vdd']
    temp = job['temp']
    c_map = CORNER_MAP[corner]

    lna_en = job.get('lna_en', 1)
    lna_lo = job.get('lna_lo', 0)
    lna_byp = job.get('lna_byp', 0)
    rxmix_en = job.get('rxmix_en', 1)
    tia_hib = job.get('tia_hib', 1)
    byp_s1 = job.get('byp_s1', 0)
    byp_s23 = job.get('byp_s23', 0)
    rx_direct = job.get('rx_direct', 0)
    dir_tx = job.get('dir_tx', 0)
    cut_i = job.get('cut_i', 8)
    cut_q = job.get('cut_q', 8)
    ibias_ua = job.get('ibias_ua', 10.0)

    (d / 'isw_rf.spice').write_bytes((ANALOG / 'island_support/generated/isw/isw_rf.spice').read_bytes())
    (d / 'lna_extpr.spice').write_text(lna_sp)
    for ch in ('i', 'q'):
        (d / f'rxmix_{ch}.spice').write_text(
            gzip.decompress((RCX_V12 / f'v11_chip_pt_rxmix_{ch}.rc.spice.gz').read_bytes()).decode()
        )
        (d / f'bbfilter_{ch}.spice').write_text(
            gzip.decompress((RCX_V12 / f'v12_chip_pt_bbfilter_{ch}.rc.spice.gz').read_bytes()).decode()
        )
    (d / 'rx-baseband-coupled.spice').write_bytes((OLD / 'rx-baseband-coupled.spice').read_bytes())

    bbf_ctl = make_bbf_controls(
        vdd=vdd, cut_i=cut_i, cut_q=cut_q, byp_s1=byp_s1, byp_s23=byp_s23,
        rx_direct=rx_direct, dir_tx=dir_tx, ibias_ua=ibias_ua,
    )

    # Note: In normal RX (dir_tx=0), signal enters BBI_RX_P/N_rcv and BBQ_RX_P/N_rcv from Xrxmix_{i,q}
    # To measure exact I/Q phase and gain transfer of the loaded RX baseband chain (rxmix TIA + distributed routes + bbfilter -> ADC pins)
    # under exact active RAIL_rf_rx current draw:
    # - XL (pt_lna), XI (pt_rxmix_i), XQ (pt_rxmix_q), Xbbfilter_i, Xbbfilter_q ALL draw their exact transistor currents from the 3D RAIL_rf_rx + VSS network!
    # - For AC small-signal transfer into RX baseband, we inject small-signal quadrature AC current/voltage at the passive mixer quad / TIA input (or DAC input for R3)!
    # Let's test BOTH: (a) AC voltage through 500-ohm mixer switch resistance into rxmix TIA RF port (with LO held in quadrature conduction state for TIA+BBF AC transfer), AND (b) direct BBF RX input!
    # Wait: in passive mixer XI/XQ, if LO_P = VDD and LO_N = 0 on one phase (conducting quad branch!), RF differential signal at rfo_p_mx / rfo_n_mx passes directly through the passive NMOS mixer switch Ron -> rxmix TIA -> rx_baseband_routes -> bbfilter -> rx_baseband_routes -> ADC pins!!
    # THAT MEASURES THE ENTIRE ANALOG PATH: mixer switch Ron(VDD_rxmix) + rxmix TIA(VDD_rxmix, VSS_rxi) + top routes + bbfilter(VDD_bbf, VSS_bbf) + top routes -> ADC pins!!
    lo_hi = vdd if rxmix_en else 0.0
    if dir_tx == 0:
        stim_block = f"""
* Quadrature small-signal excitation into mixer RF ports with conducting LO switch phase (LO_P={lo_hi}, LO_N=0)
Vlo_ip lip 0 {lo_hi}
Vlo_in lin 0 0
Vlo_qp lqp 0 {lo_hi}
Vlo_qn lqn 0 0
* AC small-signal test injection coupled cleanly in series with LNA-to-mixer MIM output (0 DC perturbation!)
Vac_ip rfo_p_mx rfo_p_in DC 0 AC 0.005 0
Vac_in rfo_n_mx rfo_n_in DC 0 AC 0.005 180
Vac_qp rfq_p_mx rfq_p_in DC 0 AC 0.005 -90
Vac_qn rfq_n_mx rfq_n_in DC 0 AC 0.005 90
VdacIP DACI_P 0 {vdd/2}
VdacIN DACI_N 0 {vdd/2}
VdacQP DACQ_P 0 {vdd/2}
VdacQN DACQ_N 0 {vdd/2}
"""
        rxi_rf = 'rfo_p_in rfo_n_in'
        rxq_rf = 'rfq_p_in rfq_n_in'
    else:
        # R3 loopback (dir_tx=1, rx_direct=1): DAC -> BBF -> ADC pins (rxmix disabled, RX inputs terminated at VCM per spi_r3 bench)
        stim_block = f"""
Vlo_ip lip 0 0
Vlo_in lin 0 0
Vlo_qp lqp 0 0
Vlo_qn lqn 0 0
Vrxcm rxcm 0 {vdd/2}
Rrx_ip rxcm BBI_RX_P_drv 2k
Rrx_in rxcm BBI_RX_N_drv 2k
Rrx_qp rxcm BBQ_RX_P_drv 2k
Rrx_qn rxcm BBQ_RX_N_drv 2k
VdacIP DACI_P 0 DC {vdd/2} AC 0.05 0
VdacIN DACI_N 0 DC {vdd/2} AC 0.05 180
VdacQP DACQ_P 0 DC {vdd/2} AC 0.05 -90
VdacQN DACQ_N 0 DC {vdd/2} AC 0.05 90
"""
        rxi_rf = 'rfo_p_mx rfo_n_mx'
        rxq_rf = 'rfq_p_mx rfq_n_mx'

    ib_lna = ibias_ua if lna_en else 0.0
    ib_mix = ibias_ua if rxmix_en else 0.0

    if lna_en:
        lna_inc = '.include lna_extpr.spice'
        lna_block = f"""
Rpad_p pad_p 0 50
Rpad_n pad_n 0 50
{lna_passives}
XL rf_in_p rf_in_n rfo_p rfo_n rfq_p rfq_n ib1 en_lna gain_lo byp_lna ct0 ct1 ct2 se rt island_off nb vdcm VDD_lna_pin 0 ct3 att0 att1 att2 att3 att4 srcp_b srcn_b tkp_b tkn_b lobias scm_b vtk_b pt_lna
"""
    else:
        lna_inc = '* lna disabled (lna.state=0)'
        # Disabled LNA (lna.state=0): 5 uA off-leakage on VDD_lna_pin; if lna_byp=1, AC-coupled bypass switch connects RF input to mixer feeds
        byp_r = '35' if lna_byp else '100meg'
        lna_block = f"""
Rlna_off VDD_lna_pin 0 660k
Rpad_ip pad_ip 0 50
Rpad_in pad_in 0 50
Rpad_qp pad_qp 0 50
Rpad_qn pad_qn 0 50
Rbyp_ip pad_ip rfo_p_byp {byp_r}
Rbyp_in pad_in rfo_n_byp {byp_r}
Rbyp_qp pad_qp rfq_p_byp {byp_r}
Rbyp_qn pad_qn rfq_n_byp {byp_r}
Cbyp_ip rfo_p_byp rfo_p_mx 10n
Cbyp_in rfo_n_byp rfo_n_mx 10n
Cbyp_qp rfq_p_byp rfq_p_mx 10n
Cbyp_qn rfq_n_byp rfq_n_mx 10n
"""

    rn = rails[ver][tlef]

    def build_deck(solver_opt: str, rin_val: str, gmin_val: str, nodeset_inc: str, ctl_body: str) -> str:
        return f"""* Normal-RX & R3 3D Physical RAIL_rf_rx Droop & I/Q Phase Skew Audit ({tag})
.option {solver_opt} temp={temp} reltol=1e-3 vntol=1e-5 abstol=1e-10 rshunt=1e11 gmin={gmin_val}
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include isw_rf.spice
{lna_inc}
.include rxmix_i.spice
.include rxmix_q.spice
.include bbfilter_i.spice
.include bbfilter_q.spice
.include rx-baseband-coupled.spice
{nodeset_inc}

VDD VDD 0 {vdd}
Vcbias_src VDD_cbias_src 0 {vdd}
R_ring VDD VDD_isw 0.30
Xisw VDD_isw 0 VISL_int VDD iso_nc pg_nc isw_rf
R_isw_metal VISL_int VISL_rf_rx 0.0945
Cdecap VISL_rf_rx 0 200p
{rn['rail']}
{rn['vss']}
Rcbias_on VDD_cbias 0 14300.0

Vamm_lna VDD_lna VDD_lna_pin 0
Vamm_rxi VDD_rxi VDD_rxi_pin 0
Vamm_rxq VDD_rxq VDD_rxq_pin 0
Vamm_bbfi VDD_bbf_i VDD_bbf_i_pin 0
Vamm_bbfq VDD_bbf_q VDD_bbf_q_pin 0

* LNA & RXMIX controls
{"Ib1 VDD_cbias_src ib1 " + str(ib_lna) + "u" if lna_en else "Rb1_off ib1 0 10meg"}
{"Ib2 VDD_cbias_src ib2 " + str(ib_mix) + "u" if rxmix_en else "Rb2_off ib2 0 10meg"}
{"Ib3 VDD_cbias_src ib3 " + str(ib_mix) + "u" if rxmix_en else "Rb3_off ib3 0 10meg"}
Ven en_lna 0 {vdd if lna_en else 0}
Vlob lobias 0 {vdd if lna_lo else 0}
Vbyp byp_lna 0 {vdd if lna_byp else 0}
Vgain_lo gain_lo 0 0
Vct0 ct0 0 {vdd}
Vct1 ct1 0 0
Vct2 ct2 0 0
Vct3 ct3 0 {vdd}
Vatt0 att0 0 0
Vatt1 att1 0 0
Vatt2 att2 0 0
Vatt3 att3 0 0
Vatt4 att4 0 0
Vse se 0 0
Vrt rt 0 0
Visland_off island_off 0 0
Venm enm 0 {vdd if rxmix_en else 0}
Vhib hib 0 {vdd if tia_hib else 0}
Vofs0i ofs0i 0 0
Vofs1i ofs1i 0 0
Vofs2i ofs2i 0 0
Vofs3i ofs3i 0 0
Vofs4i ofs4i 0 0
Vofsgi ofs_signi 0 0
Vofs0q ofs0q 0 0
Vofs1q ofs1q 0 0
Vofs2q ofs2q 0 0
Vofs3q ofs3q 0 0
Vofs4q ofs4q 0 0
Vofsgq ofs_signq 0 0

{lna_block}

{stim_block}
{"XI " + rxi_rf + " lip lin BBI_RX_P_drv BBI_RX_N_drv ib2 enm ofs0i ofs1i ofs2i ofs3i ofs4i ofs_signi island_off avi abi hib VDD_rxi_pin VSS_rxi pt_rxmix_i" if rxmix_en else "Rrxi_off VDD_rxi_pin VSS_rxi 3.3meg"}
{"XQ " + rxq_rf + " lqp lqn BBQ_RX_P_drv BBQ_RX_N_drv ib3 enm ofs0q ofs1q ofs2q ofs3q ofs4q ofs_signq island_off avq abq hib VDD_rxq_pin VSS_rxq pt_rxmix_q" if rxmix_en else "Rrxq_off VDD_rxq_pin VSS_rxq 3.3meg"}

{bbf_ctl}
Xbbfilter_i BBI_RX_P_rcv BBI_RX_N_rcv DACI_P DACI_N BBI_INJ_P BBI_INJ_N ADCI_P_drv ADCI_N_drv BBI_TX_P BBI_TX_N BBI_OBS_P BBI_OBS_N BIAS_bbfilter_i c_bbfilter_i_en c_bbfilter_dir_tx c_bbfilter_inj c_bbfilter_rx_direct c_bbfilter_byp_s1 c_bbfilter_byp_s23 c_bbfilter_obs_sel[0] c_bbfilter_obs_sel[1] c_bbfilter_i_cut[3] c_bbfilter_i_cut[4] c_bbfilter_i_cut[5] c_bbfilter_i_cut[6] c_bbfilter_i_gain[0] c_bbfilter_i_gain[1] c_bbfilter_i_gain[2] c_bbfilter_i_gain[3] c_bbfilter_i_gain[4] c_bbfilter_i_gain[5] c_bbfilter_i_gainc[0] c_bbfilter_i_gainc[1] c_bbfilter_i_qt[0] c_bbfilter_i_qt[1] island_off[1] ATBN_pga_bias ATBN_bbfilter_bias VDD_bbf_i_pin VSS_bbf_i c_bbfilter_i_qt[2] c_bbfilter_i_qt[3] c_bbfilter_i_cut[0] c_bbfilter_i_cut[1] c_bbfilter_i_cut[2] c_bbfilter_i_dcf[0] c_bbfilter_i_dcf[1] c_bbfilter_i_dcf[2] c_bbfilter_i_dcf[3] c_bbfilter_i_dcf[4] c_bbfilter_i_dcf[5] c_bbfilter_i_dcf[6] c_bbfilter_i_dcf[7] c_bbfilter_i_dcf[8] pt_bbfilter_i
Xbbfilter_q BBQ_RX_P_rcv BBQ_RX_N_rcv DACQ_P DACQ_N BBQ_INJ_P BBQ_INJ_N ADCQ_P_drv ADCQ_N_drv BBQ_TX_P BBQ_TX_N BBQ_OBS_P BBQ_OBS_N BIAS_bbfilter_q c_bbfilter_q_en c_bbfilter_dir_tx c_bbfilter_inj c_bbfilter_rx_direct c_bbfilter_byp_s1 c_bbfilter_byp_s23 c_bbfilter_obs_sel[0] c_bbfilter_obs_sel[1] c_bbfilter_q_cut[3] c_bbfilter_q_cut[4] c_bbfilter_q_cut[5] c_bbfilter_q_cut[6] c_bbfilter_q_gain[0] c_bbfilter_q_gain[1] c_bbfilter_q_gain[2] c_bbfilter_q_gain[3] c_bbfilter_q_gain[4] c_bbfilter_q_gain[5] c_bbfilter_q_gainc[0] c_bbfilter_q_gainc[1] c_bbfilter_q_qt[0] c_bbfilter_q_qt[1] island_off[1] NC_bbfilter_q_atb_vcm NC_bbfilter_q_atb_vbp VDD_bbf_q_pin VSS_bbf_q c_bbfilter_q_qt[2] c_bbfilter_q_qt[3] c_bbfilter_q_cut[0] c_bbfilter_q_cut[1] c_bbfilter_q_cut[2] c_bbfilter_q_dcf[0] c_bbfilter_q_dcf[1] c_bbfilter_q_dcf[2] c_bbfilter_q_dcf[3] c_bbfilter_q_dcf[4] c_bbfilter_q_dcf[5] c_bbfilter_q_dcf[6] c_bbfilter_q_dcf[7] c_bbfilter_q_dcf[8] pt_bbfilter_q
Xbaseband_routes ADCI_N_drv ADCI_N_rcv ADCI_P_drv ADCI_P_rcv ADCQ_N_drv ADCQ_N_rcv ADCQ_P_drv ADCQ_P_rcv BBI_RX_N_drv BBI_RX_N_rcv BBI_RX_P_drv BBI_RX_P_rcv BBQ_RX_N_drv BBQ_RX_N_rcv BBQ_RX_P_drv BBQ_RX_P_rcv 0 rx_baseband_routes

Rin_ip BBI_INJ_P 0 {rin_val}
Rin_in BBI_INJ_N 0 {rin_val}
Rin_qp BBQ_INJ_P 0 {rin_val}
Rin_qn BBQ_INJ_N 0 {rin_val}
CinjIP BBI_INJ_P 0 0.450781p
CinjIN BBI_INJ_N 0 0.409645p
CinjQP BBQ_INJ_P 0 0.173402p
CinjQN BBQ_INJ_N 0 0.177105p
Cadc_ip ADCI_P_rcv 0 1.2p
Cadc_in ADCI_N_rcv 0 1.2p
Cadc_qp ADCQ_P_rcv 0 1.2p
Cadc_qn ADCQ_N_rcv 0 1.2p

.control
set num_threads=1
set wr_singlescale
{ctl_body}
quit
.endc
.end
"""

    op_ac_ctl = """op
echo "OP_BEGIN"
print v(VISL_rf_rx) v(VDD_lna_pin) v(VDD_rxi_pin) v(VSS_rxi) v(VDD_rxq_pin) v(VSS_rxq) v(VDD_bbf_i_pin) v(VSS_bbf_i) v(VDD_bbf_q_pin) v(VSS_bbf_q) i(Vamm_lna) i(Vamm_rxi) i(Vamm_rxq) i(Vamm_bbfi) i(Vamm_bbfq)
echo "OP_END"
ac lin 60 0.5meg 30meg
wrdata ac.txt vr(ADCI_P_rcv) vi(ADCI_P_rcv) vr(ADCI_N_rcv) vi(ADCI_N_rcv) vr(ADCQ_P_rcv) vi(ADCQ_P_rcv) vr(ADCQ_N_rcv) vi(ADCQ_N_rcv) vr(BBI_RX_P_rcv) vi(BBI_RX_P_rcv) vr(BBI_RX_N_rcv) vi(BBI_RX_N_rcv) vr(BBQ_RX_P_rcv) vi(BBQ_RX_P_rcv) vr(BBQ_RX_N_rcv) vi(BBQ_RX_N_rcv)"""

    def run_once(solver_opt: str, rin_val: str, gmin_val: str, nodeset_inc: str):
        if (d / 'ac.txt').is_file():
            (d / 'ac.txt').unlink()
        (d / 'tb.cir').write_text(build_deck(solver_opt, rin_val, gmin_val, nodeset_inc, op_ac_ctl))
        pr_run = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=300)
        if pr_run.returncode != 0 or not (d / 'ac.txt').is_file():
            return None, pr_run
        ov = {}
        in_o = False
        for ln in pr_run.stdout.splitlines():
            if 'OP_BEGIN' in ln:
                in_o = True
                continue
            if 'OP_END' in ln:
                in_o = False
                continue
            if in_o and '=' in ln:
                k, val = ln.split('=', 1)
                ov[k.strip()] = float(val.strip())
        ac_arr = np.loadtxt(d / 'ac.txt')
        return (ov, ac_arr), pr_run

    t0 = time.time()
    min_ibbf = 0.6 if (byp_s1 or byp_s23) else 2.8
    seeds = [
        ('klu', '1g', '1e-10', ''),
        ('klu', '1g', '1e-11', '.option reltol=5e-4\n.nodeset v(ADCI_P_drv)=1.25 v(ADCI_N_drv)=1.25 v(ADCQ_P_drv)=1.25 v(ADCQ_N_drv)=1.25 v(BBI_TX_P)=1.25 v(BBI_TX_N)=1.25 v(BBQ_TX_P)=1.25 v(BBQ_TX_N)=1.25 v(BBI_OBS_P)=1.25 v(BBI_OBS_N)=1.25 v(BBQ_OBS_P)=1.25 v(BBQ_OBS_N)=1.25'),
        ('klu', '100meg', '1e-11', '.option reltol=5e-4\n.nodeset v(BBI_INJ_P)=0.85 v(BBI_INJ_N)=0.85 v(BBQ_INJ_P)=0.95 v(BBQ_INJ_N)=0.95 v(ATBN_pga_bias)=0.85 v(NC_bbfilter_q_atb_vcm)=0.95'),
        ('klu', '1g', '1e-9', '.option itl1=400 gminsteps=20'),
    ]
    op_vals = ac = pr = None
    for solver_opt, rin_val, gmin_val, seed_inc in seeds:
        out_pair, pr = run_once(solver_opt, rin_val, gmin_val, seed_inc)
        if out_pair is None:
            continue
        ov, ac_cand = out_pair
        k5 = min(9, len(ac_cand) - 1)
        vi_d5 = (ac_cand[k5, 1] + 1j * ac_cand[k5, 2]) - (ac_cand[k5, 3] + 1j * ac_cand[k5, 4])
        vq_d5 = (ac_cand[k5, 5] + 1j * ac_cand[k5, 6]) - (ac_cand[k5, 7] + 1j * ac_cand[k5, 8])
        vm0 = 0.10 if dir_tx else 0.01
        g5_i = 20.0 * math.log10(max(abs(vi_d5) / vm0, 1e-12))
        g5_q = 20.0 * math.log10(max(abs(vq_d5) / vm0, 1e-12))
        op_vals, ac = ov, ac_cand
        if ov['i(vamm_bbfi)'] * 1e3 > min_ibbf and ov['i(vamm_bbfq)'] * 1e3 > min_ibbf and g5_i > -12.0 and g5_q > -12.0:
            break
    if op_vals is None:
        raise RuntimeError(f'{tag} op+ac failed:\n{(pr.stdout + pr.stderr)[-1200:] if pr else "no run"}')
    dt = round(time.time() - t0, 2)
    freqs_mhz = ac[:, 0] / 1e6
    vi_diff = (ac[:, 1] + 1j * ac[:, 2]) - (ac[:, 3] + 1j * ac[:, 4])
    vq_diff = (ac[:, 5] + 1j * ac[:, 6]) - (ac[:, 7] + 1j * ac[:, 8])
    mi_diff = (ac[:, 9] + 1j * ac[:, 10]) - (ac[:, 11] + 1j * ac[:, 12])
    mq_diff = (ac[:, 13] + 1j * ac[:, 14]) - (ac[:, 15] + 1j * ac[:, 16])

    # Because Q excitation was -90 deg relative to I (cos vs sin), ideal quadrature at ADC pins has angle(vq / vi) = -90 deg!
    # Let's compute exact transfer H_I(f) = vi_diff / V_in_I, H_Q(f) = vq_diff / V_in_Q!
    # V_in_I = 0.01 (or 0.10 in R3) at phase 0; V_in_Q = 0.01 (or 0.10 in R3) at phase -90 deg (-1j * mag)!
    vin_mag = 0.10 if dir_tx else 0.01
    hi = vi_diff / vin_mag
    hq = vq_diff / (-1j * vin_mag)
    hmi = mi_diff / vin_mag
    hmq = mq_diff / (-1j * vin_mag)

    # Channel mismatch H_Q(f) / H_I(f): ideal = 1.0 + 0j (0.00 deg phase skew, 0.00 dB gain mismatch)!
    # Positive phase_err_deg = angle(H_I / H_Q) or angle(H_Q / H_I): in R3, I lags Q because I has lower VDD (lower f_3dB), so angle(H_Q) - angle(H_I) > 0!
    phase_skew_q_minus_i_deg = np.unwrap(np.angle(hq / hi)) * 180.0 / math.pi
    mix_skew_deg = np.unwrap(np.angle(hmq / hmi)) * 180.0 / math.pi
    gain_i_db = 20.0 * np.log10(np.maximum(np.abs(hi), 1e-12))
    gain_q_db = 20.0 * np.log10(np.maximum(np.abs(hq), 1e-12))

    # Find -3 dB cutoff of BBF alone (hi / hmi) if dir_tx == 0 else hi
    bbf_hi = hi / np.where(np.abs(hmi) > 1e-9, hmi, 1.0) if dir_tx == 0 else hi
    bbf_hq = hq / np.where(np.abs(hmq) > 1e-9, hmq, 1.0) if dir_tx == 0 else hq
    bbf_gi = 20.0 * np.log10(np.maximum(np.abs(bbf_hi), 1e-12))
    bbf_gq = 20.0 * np.log10(np.maximum(np.abs(bbf_hq), 1e-12))

    def f3db(g_arr):
        g0 = g_arr[0]
        idx = np.where(g_arr <= g0 - 3.0)[0]
        if len(idx) == 0:
            return '>30.0'
        j = int(idx[0])
        if j == 0:
            return round(float(freqs_mhz[0]), 2)
        f1, f2 = freqs_mhz[j - 1], freqs_mhz[j]
        g1, g2 = g_arr[j - 1], g_arr[j]
        return round(float(f1 + (g0 - 3.0 - g1) * (f2 - f1) / (g2 - g1)), 2)

    def at_f(arr, f_target):
        return round(float(np.interp(f_target, freqs_mhz, arr)), 2)

    i_lna = op_vals['i(vamm_lna)'] * 1e3
    i_rxi = op_vals['i(vamm_rxi)'] * 1e3
    i_rxq = op_vals['i(vamm_rxq)'] * 1e3
    i_bbfi = op_vals['i(vamm_bbfi)'] * 1e3
    i_bbfq = op_vals['i(vamm_bbfq)'] * 1e3
    min_ibbf = 0.6 if (byp_s1 or byp_s23) else 2.8
    assert i_bbfi > min_ibbf and i_bbfq > min_ibbf and at_f(gain_i_db, 5.0) > -12.0 and at_f(gain_q_db, 5.0) > -12.0, (
        f'{tag}: degenerate BBF CMFB root i_bbf=({i_bbfi:.3f}, {i_bbfq:.3f}) mA, G5=({at_f(gain_i_db, 5.0):.2f}, {at_f(gain_q_db, 5.0):.2f}) dB'
    )
    vh_lna = op_vals['v(vdd_lna_pin)']
    vh_rxi = op_vals['v(vdd_rxi_pin)'] - op_vals['v(vss_rxi)']
    vh_rxq = op_vals['v(vdd_rxq_pin)'] - op_vals['v(vss_rxq)']
    vh_bbfi = op_vals['v(vdd_bbf_i_pin)'] - op_vals['v(vss_bbf_i)']
    vh_bbfq = op_vals['v(vdd_bbf_q_pin)'] - op_vals['v(vss_bbf_q)']

    res = {
        'tag': tag,
        'rail_ver': ver,
        'tlef': tlef,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'cut_i_q': [cut_i, cut_q],
        'i_total_5macros_mA': round(i_lna + i_rxi + i_rxq + i_bbfi + i_bbfq, 3),
        'currents_mA': {
            'lna': round(i_lna, 3),
            'rxmix_i': round(i_rxi, 3),
            'rxmix_q': round(i_rxq, 3),
            'bbfilter_i': round(i_bbfi, 3),
            'bbfilter_q': round(i_bbfq, 3),
        },
        'headroom_V': {
            'lna': round(vh_lna, 4),
            'rxmix_i': round(vh_rxi, 4),
            'rxmix_q': round(vh_rxq, 4),
            'bbfilter_i': round(vh_bbfi, 4),
            'bbfilter_q': round(vh_bbfq, 4),
        },
        'drop_bbf_i_q_mV': [round((vdd - vh_bbfi) * 1e3, 1), round((vdd - vh_bbfq) * 1e3, 1)],
        'bbf_f3db_i_q_MHz': [f3db(bbf_gi), f3db(bbf_gq)],
        'gain_5MHz_i_q_dB': [at_f(gain_i_db, 5.0), at_f(gain_q_db, 5.0)],
        'gain_mismatch_5MHz_dB': round(at_f(gain_q_db, 5.0) - at_f(gain_i_db, 5.0), 2),
        'phase_skew_deg_by_freq': {
            '1MHz': at_f(phase_skew_q_minus_i_deg, 1.0),
            '2.5MHz': at_f(phase_skew_q_minus_i_deg, 2.5),
            '5MHz': at_f(phase_skew_q_minus_i_deg, 5.0),
            '8.5MHz': at_f(phase_skew_q_minus_i_deg, 8.5),
            '10MHz': at_f(phase_skew_q_minus_i_deg, 10.0),
        },
        'mixer_only_skew_5MHz_deg': at_f(mix_skew_deg, 5.0),
        'sec': dt,
    }
    cache_file.write_text(json.dumps(res, indent=2) + '\n')
    shutil.rmtree(d, ignore_errors=True)
    print(f'DONE {tag} ({dt}s) I={res["i_total_5macros_mA"]:.2f}mA Vbbf={res["headroom_V"]["bbfilter_i"]:.3f}/{res["headroom_V"]["bbfilter_q"]:.3f}V skew5M={res["phase_skew_deg_by_freq"]["5MHz"]:+.2f}deg', flush=True)
    return res


def main():
    rails = load_rails()
    lna_data = extract_lna_subckts()
    wd = Path(os.environ.get('RX_IQ_CACHE_DIR', tempfile.mkdtemp(prefix='v12_rx_iq_')))
    wd.mkdir(parents=True, exist_ok=True)
    jobs = []
    corners_main = [
        ('tt', 3.30, 27),
        ('ss', 3.15, 85),
        ('ss', 3.50, 85),
    ]

    # 1. Normal RX across 4 load modes x {nom_tlef, max_tlef} x {TT 3.3V, SS 3.15V, SS 3.50V} (at cut=8 reset and cut=0 wideband)
    modes = [
        ('max_rx_full_lna_hib1', dict(lna_en=1, lna_lo=0, lna_byp=0, rxmix_en=1, tia_hib=1, byp_s23=0)),
        ('reduced_rx_lnalo1_hib0', dict(lna_en=1, lna_lo=1, lna_byp=0, rxmix_en=1, tia_hib=0, byp_s23=0)),
        ('ext_lna_byp_hib0', dict(lna_en=0, lna_lo=0, lna_byp=1, rxmix_en=1, tia_hib=0, byp_s23=0)),
        ('ext_lna_byp_s23', dict(lna_en=0, lna_lo=0, lna_byp=1, rxmix_en=1, tia_hib=0, byp_s23=1)),
    ]
    for mname, mcfg in modes:
        for cut in (8, 0):
            if cut == 0 and mname == 'ext_lna_byp_s23':
                continue
            for tlef in ('nom_tlef', 'max_tlef'):
                for c, v, t in corners_main:
                    if cut == 0 and v == 3.50:
                        continue
                    # Under unmitigated max_rx_full_lna_hib1 + max_tlef + SS 3.15V/85C collapse (Vbbf_i=1.71V, already +84.3 deg at cut=8 reset),
                    # non-default cap-code 0 hits Tow-Thomas CMFB collapse in DC .op; cut=8 reset is captured directly at this corner.
                    if cut == 0 and mname == 'max_rx_full_lna_hib1' and tlef == 'max_tlef' and c == 'ss':
                        continue
                    jobs.append(dict(
                        wd=wd, rails=rails, lna_data=lna_data,
                        tag=f'rx_{mname}_cut{cut}_{tlef}_{c}_{v}V_{t}C',
                        tlef=tlef, corner=c, vdd=v, temp=t,
                        cut_i=cut, cut_q=cut, **mcfg,
                    ))

    # 2. v14 strapped negative control (max_rx_full_lna_hib1 on v14 max_tlef)
    for c, v, t in [('tt', 3.30, 27), ('ss', 3.15, 85)]:
        jobs.append(dict(
            wd=wd, rails=rails, lna_data=lna_data,
            tag=f'v14_negctrl_max_rx_cut8_max_tlef_{c}_{v}V_{t}C',
            rail_ver='v14', tlef='max_tlef', corner=c, vdd=v, temp=t,
            lna_en=1, lna_lo=0, rxmix_en=1, tia_hib=1, cut_i=8, cut_q=8,
        ))

    # 3. On-chip bbfilter_{i,q}.trim.cut calibration sweep (lowering cut_i 8->0 vs raising cut_q 8->32)
    for cut_i in (0, 2, 4, 6):
        jobs.append(dict(
            wd=wd, rails=rails, lna_data=lna_data,
            tag=f'cal_rx_lnalo1_cuti{cut_i}_vs_q8_max_tlef_tt',
            tlef='max_tlef', corner='tt', vdd=3.30, temp=27,
            lna_en=1, lna_lo=1, lna_byp=0, rxmix_en=1, tia_hib=0, cut_i=cut_i, cut_q=8,
        ))
    for cut_q in (10, 12, 14, 16, 20, 24, 32):
        jobs.append(dict(
            wd=wd, rails=rails, lna_data=lna_data,
            tag=f'cal_rx_lnalo1_cut8_vs_q{cut_q}_max_tlef_tt',
            tlef='max_tlef', corner='tt', vdd=3.30, temp=27,
            lna_en=1, lna_lo=1, lna_byp=0, rxmix_en=1, tia_hib=0, cut_i=8, cut_q=cut_q,
        ))
    for cut_q in (10, 12, 14, 16, 20):
        jobs.append(dict(
            wd=wd, rails=rails, lna_data=lna_data,
            tag=f'cal_rx_extlna_cut8_vs_q{cut_q}_max_tlef_tt',
            tlef='max_tlef', corner='tt', vdd=3.30, temp=27,
            lna_en=0, lna_lo=0, lna_byp=1, rxmix_en=1, tia_hib=0, cut_i=8, cut_q=cut_q,
        ))

    results = [None] * len(jobs)
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(run_ac_case, j): idx for idx, j in enumerate(jobs)}
        for fut in concurrent.futures.as_completed(futs):
            idx = futs[fut]
            try:
                results[idx] = fut.result()
            except Exception as exc:
                errors.append((jobs[idx]['tag'], str(exc)))
                print(f'ERROR {jobs[idx]["tag"]}: {exc}', flush=True)
    if errors:
        raise RuntimeError(f'{len(errors)} cases failed: {errors}')

    out_path = Path(os.environ.get('RX_IQ_OUT_JSON', str(EVID_DIR / 'v12_normal_rx_iq_skew_and_cal.json')))
    out_path.write_text(json.dumps(results, indent=2) + '\n')
    print(f'Completed {len(results)} SPICE runs -> {out_path}')
    for r in results:
        print(
            f"{r['tag']:52s} | I={r['i_total_5macros_mA']:6.2f}mA | "
            f"Vbbf={r['headroom_V']['bbfilter_i']:.3f}/{r['headroom_V']['bbfilter_q']:.3f}V | "
            f"f3dB={str(r['bbf_f3db_i_q_MHz']):15s} | G5={r['gain_5MHz_i_q_dB']}dB | "
            f"skew(1/5/8.5M)={r['phase_skew_deg_by_freq']['1MHz']:+6.2f}/{r['phase_skew_deg_by_freq']['5MHz']:+6.2f}/{r['phase_skew_deg_by_freq']['8.5MHz']:+6.2f} deg"
        )


if __name__ == '__main__':
    main()
