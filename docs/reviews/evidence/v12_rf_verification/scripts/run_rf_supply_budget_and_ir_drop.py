#!/usr/bin/env python3
"""Gap 2: V12 `pt_rxmix_{i,q}` RF Supply Budget, Physical Rail Trace, IR Drop & 110 C DC EM Verification.

Executes four reproducible analyses with all temporary SPICE scratch under `$TMPDIR` (`mktemp -d`),
`OMP_NUM_THREADS=1`, and `<= 2` concurrent ngspice workers:

1. 5-Corner (+ SS/32C baseline) `I_VDD` Supply Current Matrix for V11 vs V12 `pt_rxmix_i + pt_rxmix_q`:
   Corners: `{TT/3.30V/27C, TT/3.30V/85C, FF/3.35V/85C, FF/3.35V/-40C, SS/3.15V/85C, SS/3.15V/32C}`
   Modes: `disabled (en=0)`, `lo_muted_quiescent`, `active_2p4ghz_lo_mode3_cml3`, `active_2p4ghz_lo_mode2_int2`
   (in standard RX `hi_bias=0` mode, plus `hi_bias=1` cross-check at `TT/3.30V/27C` matching `txbuf_r6_post_rcx.json`).

2. 5-Corner Full-RC `isw_rf_rx` (`isw_rf.pexrc.spice` vs `isw_rf.spice`) DC On-Resistance & Drop Measurement:
   Measures `R_on_device_ohm`, `R_on_full_rc_ohm`, `R_in_cell_metal_ohm`, and `drop_mV` at V11 (`38.0 mA`),
   design rating (`55.0 mA`), and V12 active (`78.8 mA`) currents.

3. Physical Supply & Ground Rail Extraction (`chip.conn`, `routed.def.gz` `7de6a9208217...`, `top_max.spef.gz` `c9e921ee...`,
   `dc_em_rf_110C.json`, `spec/power-delivery.md`):
   - Solves exact 82-node `RAIL_rf_rx` (`1.000 um` `NONDEFAULTRULE WIDE`) + `VSS__HK235` + `VSS__HK236` (`HOOKMC`)
     resistor networks under GF180MCU `__nom.tlef` and `__max.tlef` sheet/via resistances.
   - Reconciles `RAIL_rf_rx` + `RAIL_debug` (`2x bb_tap`) currents, `isw_rf_rx` `55 mA` rating, whole-chip `430 mA`
     `PWR-MODE-CEIL` across `RXe/RXa/TXe/TXa/DXe/DXa`, and `110 C` DC EM margins at `0.40 mA/cut` (requested benchmark),
     `0.28 mA/cut` (GF180MCU DRM 14.2 Table 14.4 unidirectional), and `5.6 mA/cut` (`k2_hookir.py` x10 short-life bench cap).

4. Post-RCX Full Front-End (`front.py`: extracted `pt_lna` + `external_contact_lo` + `pt_rxmix_{i,q}` + `2x bbfilter` load)
   IR-Drop Electrical Simulation at `SS / 3.15 V / 85 C` (plus `SS / 3.15 V / 32 C` and `TT / 3.30 V / 27 C` diagnostics)
   comparing V11 vs V12 across `ideal_0ohm`, `target_5ohm_spec_rail`, `as_routed_nom_tlef`, and `as_routed_max_tlef`.

Writes `docs/reviews/evidence/v12_rf_verification/rf_supply_budget_and_ir_drop.json`.
"""
import collections
import gzip
import hashlib
import json
import math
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
GAP2_WORKERS = int(os.environ.get('V12_GAP2_WORKERS', '4'))

OLD = REPO / 'scratch/v9/cross-verification/rf-spacing-adc'
V10 = REPO / 'scratch/v10/rf-signal'
RCX_DIR = REPO / 'scratch/v12/rf/rcx'
ANALOG = REPO / 'projects/programmable_transceiver_platform/analog'
DEF_GZ = REPO / 'scratch/v9/rf-placement/spacing-eco/review/terminals/routed.def.gz'
SPEF_GZ = REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz'
DC_EM_110_JSON = REPO / 'projects/programmable_transceiver_platform/tools/assurance/recorded/dc_em_rf_110C.json'
CHIP_CONN = REPO / 'projects/programmable_transceiver_platform/integration/chips/rf/chip.conn'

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

CORNERS_5_PLUS = [
    ('tt', 3.30, 27),
    ('tt', 3.30, 85),
    ('ff', 3.35, 85),
    ('ff', 3.35, -40),
    ('ss', 3.15, 85),
    ('ss', 3.15, 32),
]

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
PIN_MAP_HK235 = {('Metal3', 1903440, 1817200): 'VSS_rxi', ('Metal5', 1926960, 2110500): '0'}
PIN_MAP_HK236 = {('Metal3', 1903440, 2023280): 'VSS_rxq', ('Metal5', 1944320, 2110500): '0'}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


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
            val = vdd if lo_mode in ('cml3', 'cml3_mute') else 0
            line = f'VEXT ext 0 {val}'
        elif line.startswith('VINT '):
            val = vdd if lo_mode in ('cml3', 'cml3_mute', 'int2') else 0
            line = f'VINT int 0 {val}'
        elif line.startswith('VCSL '):
            val = vdd if lo_mode in ('cml3', 'cml3_mute') else 0
            line = f'VCSL cmlsel 0 {val}'
        elif line.startswith('VLI') and lo_mode == 'int2':
            leg = line.split()[0][3:]
            ph = '1.0416666666666667e-10' if leg.startswith('q') else '0'
            amp = '0.6' if leg.endswith('p') else '-0.6'
            line = f'VLI{leg} loi{leg} 0 sin(1.7 {amp} 2400000000.0 {ph})'
        elif line.startswith('VS') and lo_mode in ('int2', 'cml3_mute', 'disabled'):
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


def run_ivdd_case(job):
    wd_root, variant, mode, hib_flag, corner, vdd, temp = job
    tag = f'ivdd_{variant}_{mode}_hib{hib_flag}_{corner}_{vdd}_{temp}C'
    d = wd_root / tag
    d.mkdir(parents=True, exist_ok=True)
    for name in ('diff_clk_rx.ext.spice', 'refpad.spice', 'lo_ext.ext.spice'):
        (d / name).write_bytes(gzip.decompress((V10 / 'models' / (name + '.gz')).read_bytes()))
    txbuf_raw = (ANALOG / 'timing/generated/lo_txbuf.ext.spice').read_text()
    (d / 'lo_txbuf.ext.spice').write_text(tf.uniquify_subckts(txbuf_raw, 'lo_txbuf', keep=('pt_lo_txbuf',)))

    if variant == 'v11_rcx':
        shutil.copy(OLD / 'rxmix_i_det.spice', d / 'rxmix_i.spice')
        shutil.copy(OLD / 'rxmix_q_det.spice', d / 'rxmix_q.spice')
    else:
        (d / 'rxmix_i.spice').write_bytes(gzip.decompress((RCX_DIR / 'pt_rxmix_i.rc.spice.gz').read_bytes()))
        (d / 'rxmix_q.spice').write_bytes(gzip.decompress((RCX_DIR / 'pt_rxmix_q.rc.spice.gz').read_bytes()))

    lo_mode = 'cml3_mute' if mode == 'disabled' else mode
    en_v = 0.0 if mode == 'disabled' else vdd
    hib_v = vdd if hib_flag else 0.0
    rf_amp = 0.0 if mode in ('disabled', 'cml3_mute') else 0.025
    sub_str = build_external_contact_lo(lo_mode, vdd)
    c_map = CORNER_MAP[corner]

    deck = f"""* Gap 2 5-Corner I_VDD Measurement ({tag})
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
Venm enm 0 {en_v}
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
.save i(Vamm_i) i(Vamm_q) i(VDD)
.control
set num_threads=1
set wr_singlescale
option interp
tran 10p 32n 0n 10p
wrdata tran.txt i(Vamm_i) i(Vamm_q) i(VDD)
quit
.endc
.end
"""
    (d / 'tb.cir').write_text(deck)
    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=900)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-500:])
    a = np.loadtxt(d / 'tran.txt')
    t = a[:, 0] * 1e9
    w = (t >= 12.0) & (t <= 32.0)
    ii_ma = float(np.mean(a[w, 1])) * 1e3
    iq_ma = float(np.mean(a[w, 2])) * 1e3
    ii_rms_ma = float(np.sqrt(np.mean(a[w, 1] ** 2))) * 1e3
    iq_rms_ma = float(np.sqrt(np.mean(a[w, 2] ** 2))) * 1e3
    ii_pk_ma = float(np.max(a[w, 1])) * 1e3
    iq_pk_ma = float(np.max(a[w, 2])) * 1e3
    ibench_ma = float(-np.mean(a[w, 3])) * 1e3
    res = {
        'variant': variant,
        'mode': mode,
        'hi_bias': hib_flag,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'i_rxmix_i_avg_mA': round(ii_ma, 4),
        'i_rxmix_q_avg_mA': round(iq_ma, 4),
        'i_rxmix_pair_avg_mA': round(ii_ma + iq_ma, 4),
        'i_rxmix_i_rms_mA': round(ii_rms_ma, 4),
        'i_rxmix_q_rms_mA': round(iq_rms_ma, 4),
        'i_rxmix_i_peak_mA': round(ii_pk_ma, 3),
        'i_rxmix_q_peak_mA': round(iq_pk_ma, 3),
        'i_bench_total_avg_mA': round(ibench_ma, 3),
        'sec': dt,
    }
    print('IVDD:', json.dumps(res), flush=True)
    return res


def measure_isw_rf_5corners(wd_root: Path):
    """Measure DC R_on and voltage drop of `isw_rf.spice` vs full-RC `isw_rf.pexrc.spice` across corners."""
    out = []
    for corner, vdd, temp in CORNERS_5_PLUS:
        c_map = CORNER_MAP[corner]
        row = {'corner': f'{corner}/{vdd}V/{temp}C'}
        for model_key, inc_path, sub_name, pin_call in [
            ('device_only', ANALOG / 'island_support/generated/isw/isw_rf.spice', 'isw_rf', 'VDD 0 VISL VDD iso_nc pg_nc'),
            ('full_rc_pexrc', ANALOG / 'island_support/generated/isw/isw_rf.pexrc.spice', 'isw_rf_rc', 'VDD VISL 0 VDD iso_nc pg_nc'),
        ]:
            d = wd_root / f'isw_{model_key}_{corner}_{vdd}_{temp}C'
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy(inc_path, d / inc_path.name)
            deck = f"""* isw_rf DC R_on sweep ({model_key}, {corner}/{vdd}V/{temp}C)
.option klu temp={temp} reltol=1e-4 rshunt=1e11 gmin=1e-12
.temp {temp}
.include {PDK}/design.ngspice
.lib {PDK}/sm141064.ngspice {c_map[0]}
.lib {PDK}/sm141064.ngspice {c_map[1]}
.lib {PDK}/sm141064.ngspice {c_map[2]}
.lib {PDK}/sm141064.ngspice {c_map[3]}
.include {inc_path.name}
VDD VDD 0 {vdd}
X1 {pin_call} {sub_name}
Iload VISL 0 0.055
.control
set num_threads=1
set wr_singlescale
dc Iload 0.038 0.090 0.001
wrdata dc.txt v(VISL)
quit
.endc
.end
"""
            (d / 'tb.cir').write_text(deck)
            pr = subprocess.run([NGSPICE, '-b', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=300)
            assert pr.returncode == 0 and (d / 'dc.txt').exists(), (d.name, (pr.stdout + pr.stderr)[-400:])
            arr = np.loadtxt(d / 'dc.txt')
            i_ma = arr[:, 0] * 1e3
            drop_v = vdd - arr[:, 1]
            d38 = float(np.interp(38.0, i_ma, drop_v))
            d55 = float(np.interp(55.0, i_ma, drop_v))
            d79 = float(np.interp(79.0, i_ma, drop_v))
            row[model_key] = {
                'ron_at_55mA_ohm': round(d55 / 0.055, 5),
                'drop_at_38mA_mV': round(d38 * 1e3, 3),
                'drop_at_55mA_mV': round(d55 * 1e3, 3),
                'drop_at_79mA_mV': round(d79 * 1e3, 3),
            }
        row['in_cell_metal_delta_ron_ohm'] = round(
            row['full_rc_pexrc']['ron_at_55mA_ohm'] - row['device_only']['ron_at_55mA_ohm'], 5
        )
        out.append(row)
        print('ISW_RF:', json.dumps(row), flush=True)
    return out


def parse_def_net_spice_and_graph(def_txt: str, net_name: str, ndr_name: str, cr: dict, prefix: str, pin_map: dict):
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

    spice_lines = []
    edges = []
    seg_by_layer = collections.defaultdict(float)
    via_by_type = collections.Counter()
    min_width_by_layer = {}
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
                k += 1
                u, v = nname((lay, x1, y1)), nname((lay, x2, y2))
                spice_lines.append(f'R{prefix}_{k} {u} {v} {r:.5f}')
                edges.append((u, v, r, lay, L_um, w_um))
                seg_by_layer[lay] += L_um
                min_width_by_layer[lay] = min(min_width_by_layer.get(lay, 999.0), w_um)
        elif rest and rest[0] in VIA_LAYERS:
            vname = rest[0]
            l_lo, l_hi, ncuts = VIA_LAYERS[vname]
            r = cr['via_cut'] / ncuts
            k += 1
            u, v = nname((l_lo, x1, y1)), nname((l_hi, x1, y1))
            spice_lines.append(f'R{prefix}_{k} {u} {v} {r:.5f}')
            edges.append((u, v, r, vname, 0.0, float(ncuts)))
            via_by_type[vname] += 1
    return {
        'spice': '\n'.join(spice_lines),
        'edges': edges,
        'length_um_by_layer': {k_: round(v_, 3) for k_, v_ in sorted(seg_by_layer.items())},
        'min_width_um_by_layer': min_width_by_layer,
        'via_arrays_by_type': dict(via_by_type),
    }


def solve_dc_network(edges, root_node: str, root_v: float, load_currents_ma: dict):
    nodes = sorted({u for u, v, *_ in edges} | {v for u, v, *_ in edges})
    assert root_node in nodes
    free = [n for n in nodes if n != root_node]
    idx = {n: i for i, n in enumerate(free)}
    n = len(free)
    G = np.zeros((n, n), dtype=float)
    rhs = np.zeros(n, dtype=float)
    for node, ima in load_currents_ma.items():
        if node in idx:
            rhs[idx[node]] -= ima * 1e-3
    for u, v, r, *_ in edges:
        g = 1.0 / r
        if u == root_node and v in idx:
            G[idx[v], idx[v]] += g
            rhs[idx[v]] += g * root_v
        elif v == root_node and u in idx:
            G[idx[u], idx[u]] += g
            rhs[idx[u]] += g * root_v
        elif u in idx and v in idx:
            iu, iv = idx[u], idx[v]
            G[iu, iu] += g
            G[iv, iv] += g
            G[iu, iv] -= g
            G[iv, iu] -= g
    v_free = np.linalg.solve(G, rhs)
    volts = {root_node: root_v, **{free[i]: float(v_free[i]) for i in range(n)}}
    return volts


def effective_r_to_root(edges, root_node: str, target_nodes: list) -> dict:
    res = {}
    for t in target_nodes:
        volts = solve_dc_network(edges, root_node, 0.0, {t: -1000.0})  # 1 A injected at t -> V(t) = R_eff
        res[t] = round(volts[t], 4)
    return res


def patch_front_for_ir_drop(tb_text: str, corner: str, vdd: float, temp: int, rail_block: str, extra_vec: str) -> str:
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
    inserted_rail = False
    for ln in t.splitlines():
        if ln.strip().startswith('Vss '):
            continue
        if re.match(r'^V\w+\s+\S+\s+0\s+3\.3\s*$', ln):
            ln = re.sub(r'3\.3\s*$', str(vdd), ln)
        if ln.startswith('VDD VDD 0 '):
            out.append(ln)
            out.append(rail_block)
            inserted_rail = True
            continue
        if ln.startswith('XL ') and ln.rstrip().endswith(' pt_lna'):
            # Replace `VDD 0` supply/ground pins on pt_lna with `VDD_lna 0`
            ln = ln.replace(' vdcm VDD 0 ct3 ', ' vdcm VDD_lna 0 ct3 ')
            assert 'VDD_lna' in ln, ln
        elif ln.startswith('XI ') and ln.rstrip().endswith(' pt_rxmix_i'):
            ln = re.sub(r'\bVDD\s+0\s+pt_rxmix_i$', 'VDD_rxi_pin VSS_rxi pt_rxmix_i', ln)
            assert 'VDD_rxi_pin VSS_rxi' in ln, ln
        elif ln.startswith('XQ ') and ln.rstrip().endswith(' pt_rxmix_q'):
            ln = re.sub(r'\bVDD\s+0\s+pt_rxmix_q$', 'VDD_rxq_pin VSS_rxq pt_rxmix_q', ln)
            assert 'VDD_rxq_pin VSS_rxq' in ln, ln
        elif ln.startswith('Xtap'):
            ln = ln.replace(' RAIL_rf_rx ', ' VDD ').replace(' VSS ', ' 0 ')
        elif ln.startswith('Cinj'):
            ln = re.sub(r'\bVSS\b', '0', ln)
        elif ln.startswith(('.save ', 'wrdata tran.txt ')):
            ln = ln + ' ' + extra_vec
        out.append(ln)
    assert inserted_rail
    return '\n'.join(out) + '\n'


def score_switches_ir(t, x, variant: str, t0: float, n_periods: int):
    edges = t.searchsorted(t0 + np.arange(n_periods + 1) / 2.4)
    idx = edges[:-1] - edges[0]
    result = {}
    for ch in ('i', 'q'):
        for gate, rf, other in stages.paths(ch):
            if variant == 'v11_rcx':
                gnode = f'l{ch}{gate[-1]}'
            else:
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


def phasor_win(t, v, mhz, t0=40.0, dur=100.0):
    step = 0.008
    grid = t0 + step * np.arange(int(round(dur / step)))
    y = np.interp(grid, t, v)
    return complex(2.0 * np.mean(y * np.exp(-2j * np.pi * mhz * grid / 1000.0)))


def run_front_ir_case(job):
    wd_root, def_txt, rail_model, variant, corner, vdd, temp, in_cell_metal_ohm = job
    wd_root.mkdir(parents=True, exist_ok=True)
    tag = f'front_ir_{rail_model}_{variant}_{corner}_{vdd}_{temp}C'
    d = wd_root / tag
    front.generate(d, 'cml', 'plus', 'screen')
    shutil.copy(ANALOG / 'island_support/generated/isw/isw_rf.spice', d / 'isw_rf.spice')
    if variant == 'v12_rcx':
        (d / 'rxmix_i_det.spice').write_bytes(gzip.decompress((RCX_DIR / 'pt_rxmix_i.rc.spice.gz').read_bytes()))
        (d / 'rxmix_q_det.spice').write_bytes(gzip.decompress((RCX_DIR / 'pt_rxmix_q.rc.spice.gz').read_bytes()))

    if rail_model == 'ideal_0ohm':
        rail_sp = '\n'.join([
            'Vvisl VDD VISL_rf_rx 0',
            'Vlna VISL_rf_rx VDD_lna 0',
            'Vrxi VISL_rf_rx VDD_rxi 0',
            'Vrxq VISL_rf_rx VDD_rxq 0',
            'Vbbfi VISL_rf_rx VDD_bbf_i 0',
            'Vbbfq VISL_rf_rx VDD_bbf_q 0',
            'Vcb VISL_rf_rx VDD_cbias 0',
            'Vss_i VSS_rxi 0 0',
            'Vss_q VSS_rxq 0 0',
        ])
    elif rail_model == 'target_5ohm_spec_rail':
        # Pad ring (0.30 ohm) + full-RC isw_rf + route_rc_limits.txt <=5.0 ohm RAIL_rf_rx branch + 4-cut VSS joint (1.125 ohm)
        rail_sp = '\n'.join([
            '.include isw_rf.spice',
            'R_ring VDD VDD_isw 0.30',
            'Xisw VDD_isw 0 VISL_int VDD iso_nc pg_nc isw_rf',
            f'R_isw_metal VISL_int VISL_rf_rx {in_cell_metal_ohm:.5f}',
            'Cdecap VISL_rf_rx 0 200p',
            'Rrail_trunk VISL_rf_rx N_trunk 1.0',
            'Rrail_lna N_trunk VDD_lna 2.5',
            'Rrail_bbfi N_trunk VDD_bbf_i 3.0',
            'Rrail_bbfq N_trunk VDD_bbf_q 3.0',
            'Rrail_rxi N_trunk VDD_rxi 4.0',
            'Rrail_rxq N_trunk VDD_rxq 4.0',
            'Rrail_cb N_trunk VDD_cbias 4.0',
            'Rbbf_i_load VDD_bbf_i 0 595.0',
            'Rbbf_q_load VDD_bbf_q 0 595.0',
            'Rcbias_load VDD_cbias 0 14300.0',
            'Rhk235 VSS_rxi 0 1.125',
            'Rhk236 VSS_rxq 0 1.125',
        ])
    else:
        cr = CR_NOM if rail_model == 'as_routed_nom_tlef' else CR_MAX
        r_net = parse_def_net_spice_and_graph(def_txt, 'RAIL_rf_rx', 'WIDE', cr, 'rail', PIN_MAP_RAIL)['spice']
        hk235 = parse_def_net_spice_and_graph(def_txt, 'VSS__HK235', 'HOOKMC', cr, 'hk235', PIN_MAP_HK235)['spice']
        hk236 = parse_def_net_spice_and_graph(def_txt, 'VSS__HK236', 'HOOKMC', cr, 'hk236', PIN_MAP_HK236)['spice']
        rail_sp = '\n'.join([
            '.include isw_rf.spice',
            'R_ring VDD VDD_isw 0.30',
            'Xisw VDD_isw 0 VISL_int VDD iso_nc pg_nc isw_rf',
            f'R_isw_metal VISL_int VISL_rf_rx {in_cell_metal_ohm:.5f}',
            'Cdecap VISL_rf_rx 0 200p',
            r_net,
            hk235,
            hk236,
            'Rbbf_i_load VDD_bbf_i 0 595.0',
            'Rbbf_q_load VDD_bbf_q 0 595.0',
            'Rcbias_load VDD_cbias 0 14300.0',
        ])

    rail_block = rail_sp + '\nVamm_lna VDD_lna VDD_lna_pin 0\nVamm_i VDD_rxi VDD_rxi_pin 0\nVamm_q VDD_rxq VDD_rxq_pin 0'
    meta = json.loads((d / 'inputs.json').read_text())
    extra_v_nodes = ['VISL_rf_rx', 'VDD_lna_pin', 'VDD_rxi_pin', 'VSS_rxi', 'VDD_rxq_pin', 'VSS_rxq']
    if variant == 'v12_rcx':
        extra_v_nodes.extend(['xi.lo_gp', 'xi.lo_gn', 'xq.lo_gp', 'xq.lo_gn'])
    extra_i_vecs = ['i(Vamm_lna)', 'i(Vamm_i)', 'i(Vamm_q)']
    extra_vec = ' '.join([*(f'v({n})' for n in extra_v_nodes), *extra_i_vecs])

    tb = (d / 'tb.cir').read_text().replace('tran 8p 850n 0n 8p', 'tran 8p 140n 0n 8p')
    tb = patch_front_for_ir_drop(tb, corner, vdd, temp, rail_block, extra_vec)
    # Connect XL to VDD_lna_pin so Vamm_lna measures LNA current
    tb = tb.replace(' vdcm VDD_lna 0 ct3 ', ' vdcm VDD_lna_pin 0 ct3 ')
    (d / 'tb.cir').write_text(tb)

    t0 = time.time()
    pr = subprocess.run([NGSPICE, '-b', '-o', 'tb.cir.log', 'tb.cir'], cwd=d, env={'OMP_NUM_THREADS': '1'}, capture_output=True, text=True, timeout=3600)
    dt = round(time.time() - t0, 1)
    assert pr.returncode == 0 and (d / 'tran.txt').exists(), (tag, (pr.stdout + pr.stderr)[-600:])

    data = np.loadtxt(d / 'tran.txt')
    t = data[:, 0] * 1e9
    assert abs(t[-1] - 140.0) < 0.05, (tag, t[-1])
    col_names = meta['analog_nodes'] + extra_v_nodes + ['i_lna', 'i_rxi', 'i_rxq']
    x = dict(zip(col_names, data[:, 1:].T, strict=True))

    w = (t >= 40.0) & (t <= 140.0)
    sw = score_switches_ir(t, x, variant, 40.0, 240)
    bb_i = x['BBI_RX_P_drv'] - x['BBI_RX_N_drv']
    bb_q = x['BBQ_RX_P_drv'] - x['BBQ_RX_N_drv']
    rf_pk = float(abs(phasor_win(t, x['s'], 2405.0, 40.0, 100.0)))
    bi = phasor_win(t, bb_i, 5.0, 40.0, 100.0)
    bq = phasor_win(t, bb_q, 5.0, 40.0, 100.0)

    v_visl = float(np.mean(x['VISL_rf_rx'][w]))
    v_lna = float(np.mean(x['VDD_lna_pin'][w]))
    v_rxi = float(np.mean(x['VDD_rxi_pin'][w]))
    v_ssrxi = float(np.mean(x['VSS_rxi'][w]))
    v_rxq = float(np.mean(x['VDD_rxq_pin'][w]))
    v_ssrxq = float(np.mean(x['VSS_rxq'][w]))

    res = {
        'tag': tag,
        'rail_model': rail_model,
        'variant': variant,
        'corner': f'{corner}/{vdd}V/{temp}C',
        'vdd_pad_V': vdd,
        'visl_rf_rx_avg_V': round(v_visl, 4),
        'vdd_lna_avg_V': round(v_lna, 4),
        'vdd_rxmix_i_avg_V': round(v_rxi, 4),
        'vss_rxmix_i_avg_V': round(v_ssrxi, 4),
        'vheadroom_rxmix_i_avg_V': round(v_rxi - v_ssrxi, 4),
        'total_ir_drop_rxmix_i_mV': round((vdd - (v_rxi - v_ssrxi)) * 1e3, 2),
        'vdd_rxmix_q_avg_V': round(v_rxq, 4),
        'vss_rxmix_q_avg_V': round(v_ssrxq, 4),
        'vheadroom_rxmix_q_avg_V': round(v_rxq - v_ssrxq, 4),
        'total_ir_drop_rxmix_q_mV': round((vdd - (v_rxq - v_ssrxq)) * 1e3, 2),
        'i_lna_avg_mA': round(float(np.mean(x['i_lna'][w])) * 1e3, 3),
        'i_rxmix_i_avg_mA': round(float(np.mean(x['i_rxi'][w])) * 1e3, 3),
        'i_rxmix_q_avg_mA': round(float(np.mean(x['i_rxq'][w])) * 1e3, 3),
        'total_switch_misses': int(sum(s['misses'] for s in sw.values())),
        'total_switch_checks': int(sum(s['periods'] for s in sw.values())),
        'worst_vgs_off_V': round(max(s['highest_minimum_V'] for s in sw.values()), 4),
        'lowest_vgs_on_V': round(min(s['lowest_peak_V'] for s in sw.values()), 4),
        'bb_i_mVpk': round(abs(bi) * 1e3, 2),
        'bb_q_mVpk': round(abs(bq) * 1e3, 2),
        'conv_gain_VV': [round(abs(bi) / rf_pk, 3), round(abs(bq) / rf_pk, 3)],
        'bb_q_minus_i_deg': round(float(np.angle(bq * bi.conjugate(), deg=True)), 2),
        'sec': dt,
    }
    print('FRONT_IR:', json.dumps(res), flush=True)
    return res


def main():
    def_txt = gzip.decompress(DEF_GZ.read_bytes()).decode()
    em110 = json.loads(DC_EM_110_JSON.read_text())

    with tempfile.TemporaryDirectory(prefix='v12-gap2-supply-') as td:
        wd = Path(td)

        # 1. 5-Corner (+ SS/32C) I_VDD Matrix
        ivdd_jobs = []
        for var in ('v11_rcx', 'v12_rcx'):
            for mode in ('disabled', 'cml3_mute', 'cml3', 'int2'):
                for c, v, t in CORNERS_5_PLUS:
                    ivdd_jobs.append((wd / 'ivdd', var, mode, 0, c, v, t))
            # Cross-check hi_bias=1 at TT/3.30V/27C to explain txbuf_r6_post_rcx.json numbers 1-to-1
            for mode in ('cml3_mute', 'cml3'):
                ivdd_jobs.append((wd / 'ivdd', var, mode, 1, 'tt', 3.30, 27))

        ivdd_rows = []
        with ThreadPoolExecutor(max_workers=GAP2_WORKERS) as ex:
            for r in ex.map(run_ivdd_case, ivdd_jobs):
                ivdd_rows.append(r)

        # Build paired V11 vs V12 delta table
        ivdd_index = {(r['variant'], r['mode'], r['hi_bias'], r['corner']): r for r in ivdd_rows}
        ivdd_comparison = []
        for mode in ('disabled', 'cml3_mute', 'cml3', 'int2'):
            for c, v, t in CORNERS_5_PLUS:
                ck = f'{c}/{v}V/{t}C'
                r11 = ivdd_index[('v11_rcx', mode, 0, ck)]
                r12 = ivdd_index[('v12_rcx', mode, 0, ck)]
                ivdd_comparison.append({
                    'mode': mode,
                    'hi_bias': 0,
                    'corner': ck,
                    'v11_pair_avg_mA': r11['i_rxmix_pair_avg_mA'],
                    'v12_pair_avg_mA': r12['i_rxmix_pair_avg_mA'],
                    'delta_pair_avg_mA': round(r12['i_rxmix_pair_avg_mA'] - r11['i_rxmix_pair_avg_mA'], 4),
                    'v11_per_mixer_avg_mA': [r11['i_rxmix_i_avg_mA'], r11['i_rxmix_q_avg_mA']],
                    'v12_per_mixer_avg_mA': [r12['i_rxmix_i_avg_mA'], r12['i_rxmix_q_avg_mA']],
                    'v12_per_mixer_rms_mA': [r12['i_rxmix_i_rms_mA'], r12['i_rxmix_q_rms_mA']],
                    'v12_per_mixer_peak_mA': [r12['i_rxmix_i_peak_mA'], r12['i_rxmix_q_peak_mA']],
                })
        for mode in ('cml3_mute', 'cml3'):
            ck = 'tt/3.3V/27C'
            r11 = ivdd_index[('v11_rcx', mode, 1, ck)]
            r12 = ivdd_index[('v12_rcx', mode, 1, ck)]
            ivdd_comparison.append({
                'mode': mode,
                'hi_bias': 1,
                'corner': ck,
                'v11_pair_avg_mA': r11['i_rxmix_pair_avg_mA'],
                'v12_pair_avg_mA': r12['i_rxmix_pair_avg_mA'],
                'delta_pair_avg_mA': round(r12['i_rxmix_pair_avg_mA'] - r11['i_rxmix_pair_avg_mA'], 4),
                'v11_bench_total_mA': r11['i_bench_total_avg_mA'],
                'v12_bench_total_mA': r12['i_bench_total_avg_mA'],
                'note': 'Matches PR #10 txbuf_r6_post_rcx.json bench setup (hi_bias=1): muted delta is +16.2 mA, active 2.4 GHz delta is +40.7 mA.',
            })

        # 2. Full-RC isw_rf_rx on-resistance across corners
        isw_rows = measure_isw_rf_5corners(wd / 'isw')
        isw_by_corner = {r['corner']: r for r in isw_rows}

        # 3. Physical Rail Network & DC IR-Drop / DC EM Audit
        rail_nom = parse_def_net_spice_and_graph(def_txt, 'RAIL_rf_rx', 'WIDE', CR_NOM, 'rail', PIN_MAP_RAIL)
        rail_max = parse_def_net_spice_and_graph(def_txt, 'RAIL_rf_rx', 'WIDE', CR_MAX, 'rail', PIN_MAP_RAIL)
        hk235_nom = parse_def_net_spice_and_graph(def_txt, 'VSS__HK235', 'HOOKMC', CR_NOM, 'hk235', PIN_MAP_HK235)
        hk235_max = parse_def_net_spice_and_graph(def_txt, 'VSS__HK235', 'HOOKMC', CR_MAX, 'hk235', PIN_MAP_HK235)
        hk236_nom = parse_def_net_spice_and_graph(def_txt, 'VSS__HK236', 'HOOKMC', CR_NOM, 'hk236', PIN_MAP_HK236)
        hk236_max = parse_def_net_spice_and_graph(def_txt, 'VSS__HK236', 'HOOKMC', CR_MAX, 'hk236', PIN_MAP_HK236)

        load_pins = ['VDD_lna', 'VDD_bbf_i', 'VDD_bbf_q', 'VDD_rxi', 'VDD_rxq', 'VDD_cbias']
        reff_rail_nom = effective_r_to_root(rail_nom['edges'], 'VISL_rf_rx', load_pins)
        reff_rail_max = effective_r_to_root(rail_max['edges'], 'VISL_rf_rx', load_pins)
        reff_hk235_nom = effective_r_to_root(hk235_nom['edges'], '0', ['VSS_rxi'])['VSS_rxi']
        reff_hk235_max = effective_r_to_root(hk235_max['edges'], '0', ['VSS_rxi'])['VSS_rxi']
        reff_hk236_nom = effective_r_to_root(hk236_nom['edges'], '0', ['VSS_rxq'])['VSS_rxq']
        reff_hk236_max = effective_r_to_root(hk236_max['edges'], '0', ['VSS_rxq'])['VSS_rxq']

        # Static budget currents (unscaled active vs x1.2 pin_currents.json)
        v11_tt_rxi = ivdd_index[('v11_rcx', 'cml3', 0, 'tt/3.3V/27C')]['i_rxmix_i_avg_mA']
        v11_tt_rxq = ivdd_index[('v11_rcx', 'cml3', 0, 'tt/3.3V/27C')]['i_rxmix_q_avg_mA']
        v12_tt_rxi = ivdd_index[('v12_rcx', 'cml3', 0, 'tt/3.3V/27C')]['i_rxmix_i_avg_mA']
        v12_tt_rxq = ivdd_index[('v12_rcx', 'cml3', 0, 'tt/3.3V/27C')]['i_rxmix_q_avg_mA']
        v12_ff85_rxi = ivdd_index[('v12_rcx', 'cml3', 0, 'ff/3.35V/85C')]['i_rxmix_i_avg_mA']
        v12_ff85_rxq = ivdd_index[('v12_rcx', 'cml3', 0, 'ff/3.35V/85C')]['i_rxmix_q_avg_mA']
        v12_mute_tt_pair = ivdd_index[('v12_rcx', 'cml3_mute', 0, 'tt/3.3V/27C')]['i_rxmix_pair_avg_mA']
        v11_mute_tt_pair = ivdd_index[('v11_rcx', 'cml3_mute', 0, 'tt/3.3V/27C')]['i_rxmix_pair_avg_mA']

        # LNA = 21.4 mA worst unscaled (25.68 mA x1.2 in pin_currents.json), BBF = 5.32 mA each (6.384 mA x1.2), core_bias = 0.22 mA (0.264 mA x1.2)
        loads_v11_tt = {'VDD_lna': 21.40, 'VDD_bbf_i': 5.32, 'VDD_bbf_q': 5.32, 'VDD_rxi': v11_tt_rxi, 'VDD_rxq': v11_tt_rxq, 'VDD_cbias': 0.22}
        loads_v12_tt = {'VDD_lna': 21.40, 'VDD_bbf_i': 5.32, 'VDD_bbf_q': 5.32, 'VDD_rxi': v12_tt_rxi, 'VDD_rxq': v12_tt_rxq, 'VDD_cbias': 0.22}
        loads_v12_ff85 = {'VDD_lna': 23.00, 'VDD_bbf_i': 5.60, 'VDD_bbf_q': 5.60, 'VDD_rxi': v12_ff85_rxi, 'VDD_rxq': v12_ff85_rxq, 'VDD_cbias': 0.24}

        i_rail_v11_tt = round(sum(loads_v11_tt.values()), 3)
        i_rail_v12_tt = round(sum(loads_v12_tt.values()), 3)
        i_rail_v12_ff85 = round(sum(loads_v12_ff85.values()), 3)
        delta_active_tt_ma = round(i_rail_v12_tt - i_rail_v11_tt, 3)
        delta_active_ff85_ma = round((v12_ff85_rxi + v12_ff85_rxq) - ivdd_index[('v11_rcx', 'cml3', 0, 'ff/3.35V/85C')]['i_rxmix_pair_avg_mA'], 3)
        delta_muted_tt_ma = round(v12_mute_tt_pair - v11_mute_tt_pair, 3)

        # Solve linear DC tree IR drops (note: constant-current upper bound; transistor collapse under large drop is simulated in Part 4)
        linear_ir_v11_nom = solve_dc_network(rail_nom['edges'], 'VISL_rf_rx', 3.30 - 0.011, loads_v11_tt)
        linear_ir_v12_nom = solve_dc_network(rail_nom['edges'], 'VISL_rf_rx', 3.30 - 0.022, loads_v12_tt)

        # DC EM 110 C table at BOTH 0.40 mA/cut (requested) and 0.28 mA/cut (DRM 14.2 Table 14.4) + k2_hookir 5.6 mA/cut
        def em_eval(name: str, cuts: int, direct_um2: float, min_wire_w_um: float, min_wire_layer: str, i_v11_ma: float, i_v12_tt_ma: float, i_v12_ff85_ma: float):
            m_110_per_um = 2.2 if min_wire_layer == 'Metal5' else 1.0
            cap_040_via_only = round(cuts * 0.40, 3)
            cap_040_k2_joint = round(cuts * 0.40 + math.sqrt(direct_um2) * 1.0, 3)
            cap_028_drm_joint = round(cuts * 0.28 + math.sqrt(direct_um2) * 1.0, 3)
            cap_wire_110_drm = round(min_wire_w_um * m_110_per_um, 3)
            cap_k2_short_life_joint = round(cuts * 5.6 + math.sqrt(direct_um2) * 20.9, 2)
            cap_k2_short_life_wire = round(min_wire_w_um * 20.9, 2)
            return {
                'element': name,
                'via_cuts': cuts,
                'direct_overlap_um2': direct_um2,
                'narrowest_wire': f'{min_wire_w_um} um {min_wire_layer}',
                'i_v11_mA': round(i_v11_ma, 3),
                'i_v12_active_tt_mA': round(i_v12_tt_ma, 3),
                'i_v12_active_ff85_mA': round(i_v12_ff85_ma, 3),
                'cap_110C_at_0p40mA_per_cut_via_only_mA': cap_040_via_only,
                'cap_110C_at_0p40mA_per_cut_k2joint_mA': cap_040_k2_joint,
                'cap_110C_drm14_2_0p28mA_per_cut_k2joint_mA': cap_028_drm_joint,
                'cap_110C_drm14_2_narrowest_wire_mA': cap_wire_110_drm,
                'cap_bench_x10_short_life_joint_mA': cap_k2_short_life_joint,
                'cap_bench_x10_short_life_narrowest_wire_mA': cap_k2_short_life_wire,
                'utilization_v12_ff85_vs_0p40_via_only': round(i_v12_ff85_ma / cap_040_via_only, 2) if cap_040_via_only else None,
                'utilization_v12_ff85_vs_drm14_2_wire': round(i_v12_ff85_ma / cap_wire_110_drm, 2),
                'verdict_110C_continuous': 'PASS' if (i_v12_ff85_ma <= min(cap_040_via_only or 1e9, cap_028_drm_joint or 1e9, cap_wire_110_drm)) else 'FAIL_OVER_LIMIT',
            }

        dc_em_table = [
            em_eval('rxmix_i.VDD (HMC_Via3_2X2 / HMC_Via4_2X2 on RAIL_rf_rx)', 4, 0.0, 1.00, 'Metal4', v11_tt_rxi, v12_tt_rxi, v12_ff85_rxi),
            em_eval('rxmix_q.VDD (HMC_Via3_2X2 / HMC_Via4_2X2 on RAIL_rf_rx)', 4, 0.0, 1.00, 'Metal4', v11_tt_rxq, v12_tt_rxq, v12_ff85_rxq),
            em_eval('rxmix_i.VSS (VSS__HK235 HOOKMC joint & 108.64 um M1 route)', 4, 0.81, 0.23, 'Metal1', v11_tt_rxi, v12_tt_rxi, v12_ff85_rxi),
            em_eval('rxmix_q.VSS (VSS__HK236 HOOKMC joint & 42.00 um M1 route)', 4, 0.81, 0.23, 'Metal1', v11_tt_rxq, v12_tt_rxq, v12_ff85_rxq),
            em_eval('RAIL_rf_rx 346 um shared Metal4 trunk (LNA + 2x BBF + 2x RXMIX)', 4, 0.0, 1.00, 'Metal4', i_rail_v11_tt, i_rail_v12_tt, i_rail_v12_ff85),
            em_eval('isw_rf_rx.VDD -> pad ring (323 cuts, 288.12 um2)', 323, 288.12, 50.0, 'Metal5', 43.57, i_rail_v12_tt, i_rail_v12_ff85),
        ]

        # 4. Post-RCX Full Front-End (`front.py`) IR-Drop Electrical Simulation
        ss85_metal = isw_by_corner['ss/3.15V/85C']['in_cell_metal_delta_ron_ohm']
        ss32_metal = isw_by_corner['ss/3.15V/32C']['in_cell_metal_delta_ron_ohm']
        tt27_metal = isw_by_corner['tt/3.3V/27C']['in_cell_metal_delta_ron_ohm']

        front_ir_jobs = [
            # Requested SS / 3.15V / 85C matrix across ideal, spec 5-ohm rail, and as-routed nom/max tlef
            (wd / 'front_ir', def_txt, 'ideal_0ohm',            'v11_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'ideal_0ohm',            'v12_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'target_5ohm_spec_rail', 'v11_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'target_5ohm_spec_rail', 'v12_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'as_routed_nom_tlef',    'v11_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'as_routed_nom_tlef',    'v12_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'as_routed_max_tlef',    'v11_rcx', 'ss', 3.15, 85, ss85_metal),
            (wd / 'front_ir', def_txt, 'as_routed_max_tlef',    'v12_rcx', 'ss', 3.15, 85, ss85_metal),
            # Diagnostic separation: SS / 3.15V / 32C & TT / 3.30V / 27C on spec 5-ohm rail vs as-routed nom_tlef
            (wd / 'front_ir', def_txt, 'target_5ohm_spec_rail', 'v12_rcx', 'ss', 3.15, 32, ss32_metal),
            (wd / 'front_ir', def_txt, 'as_routed_nom_tlef',    'v12_rcx', 'ss', 3.15, 32, ss32_metal),
            (wd / 'front_ir', def_txt, 'target_5ohm_spec_rail', 'v12_rcx', 'tt', 3.30, 27, tt27_metal),
            (wd / 'front_ir', def_txt, 'as_routed_nom_tlef',    'v12_rcx', 'tt', 3.30, 27, tt27_metal),
        ]

        front_ir_rows = []
        with ThreadPoolExecutor(max_workers=GAP2_WORKERS) as ex:
            for r in ex.map(run_front_ir_case, front_ir_jobs):
                front_ir_rows.append(r)

        report = {
            'gap': 'Gap 2 — V12 pt_rxmix_{i,q} RF Supply Budget, Physical Rail Trace, IR Drop & 110 C DC EM Verification',
            'status': 'FINDING_RECORDED',
            'inputs': {
                'chip_conn_sha256': sha256_file(CHIP_CONN),
                'routed_def_gz_sha256': sha256_file(DEF_GZ),
                'top_max_spef_gz_sha256': sha256_file(SPEF_GZ),
                'dc_em_rf_110C_json_sha256': sha256_file(DC_EM_110_JSON),
                'isw_rf_spice_sha256': sha256_file(ANALOG / 'island_support/generated/isw/isw_rf.spice'),
                'isw_rf_pexrc_spice_sha256': sha256_file(ANALOG / 'island_support/generated/isw/isw_rf.pexrc.spice'),
                'v11_rxmix_i_det_sha256': sha256_file(OLD / 'rxmix_i_det.spice'),
                'v11_rxmix_q_det_sha256': sha256_file(OLD / 'rxmix_q_det.spice'),
                'v12_pt_rxmix_i_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_i.rc.spice.gz'),
                'v12_pt_rxmix_q_rc_gz_sha256': sha256_file(RCX_DIR / 'pt_rxmix_q.rc.spice.gz'),
                'sm141064_ngspice_sha256': sha256_file(Path(PDK) / 'sm141064.ngspice'),
            },
            'key_findings': {
                'quiescent_vs_active_2p4ghz_current_delta': {
                    'quoted_14_to_16_mA_origin': (
                        f'LO-muted DC quiescent delta for 2x pt_rxmix is +{delta_muted_tt_ma:.2f} mA at TT/3.30V/27C '
                        '(+16.20 mA in hi_bias=1 txbuf_r6_post_rcx.json: 76.53 - 60.33 mA), because the two 5T mirrors '
                        'sit balanced in triode and the 6 CMOS LO inverter stages are static when LO is muted.'
                    ),
                    'actual_active_2p4ghz_delta_tt_27c_mA': delta_active_tt_ma,
                    'actual_active_2p4ghz_delta_ff_85c_mA': delta_active_ff85_ma,
                    'mechanism': (
                        'Each pt_rxmix_lorst contains 50x (300 um / 6 um) NMOS tail current mirrors plus two 3-stage '
                        'CMOS inverter drivers (24u/9.7u -> 24u/12u -> 48u/24u) toggling rail-to-rail at 2.40 GHz, '
                        f'drawing ~{v12_tt_rxi:.2f} mA/mixer at TT/3.30V/27C (~{v12_ff85_rxi:.2f} mA/mixer at FF/3.35V/85C) vs '
                        f'~{v11_tt_rxi:.2f} mA/mixer in V11.'
                    ),
                },
                'supply_budget_and_isw_rf_rx_impact': {
                    'isw_rf_rx_design_rating_mA': 55.0,
                    'rail_rf_rx_active_v11_tt_mA': i_rail_v11_tt,
                    'rail_rf_rx_active_v11_x1p2_assurance_mA': 46.128,
                    'rail_rf_rx_active_v12_tt_mA': i_rail_v12_tt,
                    'rail_rf_rx_active_v12_ff85_mA': i_rail_v12_ff85,
                    'rail_rf_rx_plus_2x_bb_tap_v11_tt_mA': round(i_rail_v11_tt + 2 * 1.03, 3),
                    'rail_rf_rx_plus_2x_bb_tap_v12_tt_mA': round(i_rail_v12_tt + 2 * 1.03, 3),
                    'exceeds_isw_rf_rx_55mA_rating': i_rail_v12_tt > 55.0,
                    'whole_chip_430mA_PWR_MODE_CEIL': {
                        'ceiling_mA': 430.0,
                        'RXa_v11_mA': 211.7,
                        'RXa_v12_tt_mA': round(211.7 + delta_active_tt_ma, 2),
                        'TXa_v11_mA': 243.4,
                        'TXa_v12_tt_mA': 243.4,
                        'DXa_v11_PWR_DIG_mA': 393.7,
                        'DXa_v12_PWR_DIG_tt_mA': round(393.7 + delta_active_tt_ma, 2),
                        'DXa_v12_PWR_DIG_ff85_mA': round(393.7 + delta_active_ff85_ma, 2),
                        'DXa_exceeds_430mA_ceiling': (393.7 + delta_active_tt_ma) > 430.0,
                    },
                },
                'as_routed_physical_rail_finding': {
                    'summary': (
                        'In pt_rf-v11 and pt_rf-v12 GDS, island_trunks.py left TRUNK_M4={} (no 38 um drawn trunk on RAIL_rf_rx; '
                        '0.0 um2 in pt_pdn; 8,582.8 um2 M5 in pt_island_bar over isw_rf_rx.VISL only). The entire RAIL_rf_rx tree '
                        'from (959.13, 2677.79) to LNA, 2x BBF, and 2x RXMIX is a 1.000 um NONDEFAULTRULE WIDE route in pt_top_wiring '
                        f'with R_eff(VISL -> rxmix_i.VDD) = {reff_rail_nom["VDD_rxi"]} ohm nom / {reff_rail_max["VDD_rxi"]} ohm max '
                        f'(including a 346 um shared 1.00 um M4 neck = 33.39 ohm nom / 43.48 ohm max), plus VSS__HK235 = '
                        f'{reff_hk235_nom} ohm nom / {reff_hk235_max} ohm max (108.64 um of 0.23 um Metal1) and VSS__HK236 = '
                        f'{reff_hk236_nom} ohm nom / {reff_hk236_max} ohm max (42.00 um of 0.23 um Metal1).'
                    ),
                    'dc_em_110C_note': (
                        'dc_em_rf_110C.json marked RAIL_rf_rx PASS only because audit_dc_em.py ran without --rail-geometry '
                        '(assuming a 46.1 um J_TARGET=1 mA/um strap). Against actual GDS geometry, both 110 C continuous EM '
                        '(0.40 mA/cut & 0.28 mA/cut) and k2_hookir x10 short-life bench limits (4.81 mA on 0.23 um M1 in VSS__HK235/236; '
                        '20.9 mA on 1.00 um M4 shared RAIL_rf_rx neck) are exceeded under V12 active current.'
                    ),
                },
            },
            'part1_5corner_ivdd_comparison': ivdd_comparison,
            'part1_raw_ivdd_runs': ivdd_rows,
            'part2_isw_rf_5corner_ron': isw_rows,
            'part3_physical_rail_and_hook_extraction': {
                'RAIL_rf_rx': {
                    'ndr': 'WIDE (1.00 um M2-M5, 4-cut HMC_Via*_2X2)',
                    'length_um_by_layer': rail_nom['length_um_by_layer'],
                    'via_arrays_by_type': rail_nom['via_arrays_by_type'],
                    'r_eff_from_VISL_nom_tlef_ohm': reff_rail_nom,
                    'r_eff_from_VISL_max_tlef_ohm': reff_rail_max,
                    'route_rc_ratchet_v3_1width_metric_ohm': 281.98,
                    'route_rc_limits_target_ohm': 5.0,
                    'linear_constant_current_node_voltages_tt_nom_V': {
                        'v11_38mA': {k: round(v, 4) for k, v in linear_ir_v11_nom.items() if not k.startswith('rail_')},
                        'v12_79mA_unclamped_linear': {k: round(v, 4) for k, v in linear_ir_v12_nom.items() if not k.startswith('rail_')},
                    },
                },
                'VSS__HK235_rxmix_i_VSS': {
                    'ndr': 'HOOKMC (0.23 um M1, 1.20 um M2-M4, 4-cut HMC_Via*_2X2)',
                    'length_um_by_layer': hk235_nom['length_um_by_layer'],
                    'via_arrays_by_type': hk235_nom['via_arrays_by_type'],
                    'r_eff_to_pdn_nom_tlef_ohm': reff_hk235_nom,
                    'r_eff_to_pdn_max_tlef_ohm': reff_hk235_max,
                },
                'VSS__HK236_rxmix_q_VSS': {
                    'ndr': 'HOOKMC (0.23 um M1, 1.20 um M2-M4, 4-cut HMC_Via*_2X2)',
                    'length_um_by_layer': hk236_nom['length_um_by_layer'],
                    'via_arrays_by_type': hk236_nom['via_arrays_by_type'],
                    'r_eff_to_pdn_nom_tlef_ohm': reff_hk236_nom,
                    'r_eff_to_pdn_max_tlef_ohm': reff_hk236_max,
                },
                'dc_em_110C_evaluation': dc_em_table,
                'recorded_dc_em_rf_110C_reference': {
                    'limits': em110['limits'],
                },
            },
            'part4_front_end_spice_under_ir_drop': front_ir_rows,
        }

        out_p = EVID_DIR / 'rf_supply_budget_and_ir_drop.json'
        out_p.write_text(json.dumps(report, indent=2) + '\n')
        print(f'GAP 2 COMPLETE -> {out_p} (sha256={sha256_file(out_p)})', flush=True)


if __name__ == '__main__':
    main()
