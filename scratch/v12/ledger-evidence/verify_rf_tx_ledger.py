#!/usr/bin/env python3
"""Reproducible 23-corner full-R+C verification of pt_rf unmodified TX/DAC/LO-buffer requirements:
  1) RF-BLE-IBE  (BLE 1M GFSK in-band emissions <= -20 dBm @ +-2 MHz, <= -30 dBm @ >= +-3 MHz incl. 40 MS/s DAC ZOH image)
  2) RF-154-PSD  (IEEE 802.15.4 O-QPSK PSD <= -20 dBr and <= -30 dBm at |f - fc| > 3.5 MHz incl. 40 MS/s DAC ZOH image)
  3) RF-TX-MUTE  (Audited across TT/SS/FF x typ/high full transistor-level XPAD: ~34-38 dB < 40 dB -> honestly NOT graduated)
  4) RF-154-EVM  (Audited across 23 PVT corners + pessimistic 2 dB/Q=20/37C: EVM <= 35% met, P_out < -3 dBm -> NOT graduated)

Operates exclusively in sel_dac=1 (consolidation.bbfilter.tx_dac_direct=1) direct-DAC mode so the verified
signal path uses ONLY unmodified V11/V12/V13 blocks:
  - pt_rfdriver (dbdd4205...)  extracted full R+C via Magic 8.3.678 + gatefix.py
  - pt_lo_txbuf (27049b2e...)  extracted full R+C via Magic 8.3.678
  - pt_txmix_i  (7401b147...)  extracted full R+C (scratch/v9/rf-tx/low-current/pt_txmix_i.rc.spice)
  - pt_txmix_q  (47a81a7a...)  extracted full R+C (scratch/v9/rf-tx/low-current/pt_txmix_q.rc.spice)
  - pt_txsum    (7f8747d8...)  extracted full R+C (scratch/v9/rf-tx/low-current/pt_txsum.rc.spice)
  - pad_rftxpad (12e14aaf...)  physical-r-{typ,high}.spice
  - pt_dac_i    (0253061b...)  scratch/v8/rf-chain/dac/released-dac-i.json
  - pt_dac_q    (dc84eebf...)  scratch/v8/rf-chain/dac/released-dac-q.json

Supports standalone execution (--out rf_ledger_results.json) as well as sharded AWS Spot execution
(e.g. positional `0/6:2` + `--merge shard_*.json --out rf_ledger_results.json`).
Enforces OMP_NUM_THREADS=1 on every ngspice / magic invocation.
"""
import argparse, concurrent.futures, gzip, hashlib, json, math, os, re, resource, shutil, subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np
from scipy import signal

REPO = Path(__file__).resolve().parents[3]
PROJ = REPO / 'projects/programmable_transceiver_platform'
CACHE_DIR = Path(__file__).resolve().parent / 'rcx_cache'


def discover_pdk_ds(user_root: Path | None = None) -> Path:
    cands = []
    if user_root is not None:
        cands.append(user_root)
    if os.environ.get('PDK_ROOT'):
        cands.append(Path(os.environ['PDK_ROOT']))
    cands += [
        Path('/Users/rwalters/pdks/pdk-root'),
        Path('/opt/pdk'),
        Path('/usr/local/share/pdk'),
        Path('/usr/share/pdk'),
    ]
    for c in cands:
        if (c / 'gf180mcuD/libs.tech/ngspice/sm141064.ngspice').exists():
            return c / 'gf180mcuD'
        if (c / 'libs.tech/ngspice/sm141064.ngspice').exists():
            return c
    raise RuntimeError(f'Could not locate gf180mcuD ngspice models in {cands}')


NGSPICE_DEFAULT = Path(os.environ.get('NGSPICE_BIN') or shutil.which('ngspice') or '/Users/rwalters/.local/bin/ngspice')


def anchor_floating_conductors(text: str, resistance: float) -> tuple[str, list[dict]]:
    """Give capacitor-only extracted conductors a declared numerical DC path (matches analog/pads/loading_audit.py)."""
    text = re.sub(r'\n\+\s*', ' ', text)
    output, caps, connected, cell, anchors = [], set(), set(), None, []
    for line in text.splitlines():
        f = line.split()
        if f and f[0] == '.subckt':
            cell = f[1]
            caps = set()
            connected = set(f[2:])
        elif f and f[0].startswith('C') and cell:
            caps.update(f[1:3])
        elif f and f[0] == '.ends':
            for node in sorted(caps - connected - {'0', 'VSS'}):
                output.append(f'RNUM_FLOAT_{len(anchors)} {node} VSS {resistance:g}')
                anchors.append({'cell': cell, 'node': node, 'resistance_ohm': resistance})
            cell = None
        elif cell and f and not f[0].startswith(('*', '.')):
            connected.update(f[1:])
        output.append(line)
    return '\n'.join(output) + '\n', anchors

ENV = {**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}

F_LO = 2.44e9
T_LO = 1.0 / F_LO
FS_SIM = 320e6
FS_DAC = 40e6
OVS_DAC = int(round(FS_SIM / FS_DAC))  # 8

CORNERS_23 = (
    [('typical', 27, 3.30)]
    + [(p, t, v) for p in ('typical', 'ss', 'ff', 'sf', 'fs') for t in (22, 32) for v in (3.15, 3.35)]
    + [('ss', 22, 3.50), ('ss', 32, 3.50)]
)

AMAM_VINS = (0.00, 0.06, 0.18, 0.38, 0.68, 1.00, 1.40)

EXPECTED_GDS = {
    'pt_rfdriver': ('projects/programmable_transceiver_platform/analog/rf_tx/generated/rfdriver.gds',
                    'dbdd420522d2e41c9d955b99685f841790de431597bcf3ec928d23cdfa579963'),
    'pt_lo_txbuf': ('projects/programmable_transceiver_platform/analog/timing/generated/lo_txbuf.gds',
                    '27049b2e0bb5a7a85ecd8a3ceff877d41b6a1c1ccee249b0fa2c8a9b7ee9f667'),
    'pt_txmix_i':  ('projects/programmable_transceiver_platform/analog/rf_tx/generated/txmix_i.gds',
                    '7401b14714ef5b8ae8e37016238838ff582b3765901266c0aa8e0fae069e4c6d'),
    'pt_txmix_q':  ('projects/programmable_transceiver_platform/analog/rf_tx/generated/txmix_q.gds',
                    '47a81a7ab18260dc20cc111d78fcbc14df83a06a0aa18d47ae21cd79e2ebc797'),
    'pt_txsum':    ('projects/programmable_transceiver_platform/analog/rf_tx/generated/txsum.gds',
                    '7f8747d8a54434627517084289b137c5f362ba2531c9d68333ecfc4c359350e5'),
    'pad_rftxpad': ('projects/programmable_transceiver_platform/analog/pads/generated/stress-safe-families/rf-tx/pad.gds',
                    '12e14aafe915c6fd075963f0534c7e76f5ff251334aa9045ff254028807baf65'),
    'pt_dac_i':    ('projects/programmable_transceiver_platform/analog/converters/generated/dac_i.gds',
                    '0253061b32444a6a604e2c92708cf1c3b5b92d9fb880a2d3870c1410951ece60'),
    'pt_dac_q':    ('projects/programmable_transceiver_platform/analog/converters/generated/dac_q.gds',
                    'dc84eebf89cfe0d2ad0b888fd9cf73d4629cbae01851d689b25058079cc66b71'),
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _limit_nofile():
    try:
        _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (min(1024, hard), hard))
    except Exception:
        pass


def prepare_rc_block(magic_bin: Path | None, pdk_ds: Path, gds_path: Path, top: str, ref_spice: Path,
                     out_dir: Path, apply_gatefix: bool = False, force_extract: bool = False) -> Path:
    """Load SHA-verified cached Magic 8.3.678 R+C netlist or extract fresh from GDS."""
    fname = f'{top}.rc_gf.spice' if apply_gatefix else f'{top}.rc.spice'
    final_file = out_dir / fname
    if final_file.exists() and final_file.stat().st_size > 1000 and not force_extract:
        return final_file

    out_dir.mkdir(parents=True, exist_ok=True)
    cache_manifest = CACHE_DIR / 'manifest.json'
    cache_gz = CACHE_DIR / f'{fname}.gz'
    if not force_extract and cache_manifest.exists() and cache_gz.exists():
        meta = json.loads(cache_manifest.read_text())[fname]
        if sha256_file(cache_gz) != meta['gzip_sha256']:
            raise RuntimeError(f'Cached {cache_gz} gzip SHA mismatch')
        raw = gzip.decompress(cache_gz.read_bytes())
        if hashlib.sha256(raw).hexdigest() != meta['uncompressed_sha256']:
            raise RuntimeError(f'Cached {cache_gz} uncompressed SHA mismatch')
        final_file.write_bytes(raw)
        return final_file

    if magic_bin is None or not magic_bin.exists():
        raise RuntimeError(f'Magic binary {magic_bin} not found and no cached {cache_gz}')

    c_dir, r_dir = out_dir / 'c', out_dir / 'r'
    for d in (c_dir, r_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
        shutil.copy(gds_path, d / 'in.gds')

    common = f"""crashbackups stop
drc off
gds read in.gds
load {top}
flatten {top}_flat
load {top}_flat
select top cell
extract do capacitance
extract do coupling
"""
    tail = """ext2spice lvs
ext2spice hierarchy off
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
"""
    (c_dir / 'conly.tcl').write_text(common + 'extract no resistance\nextract all\n' + tail + 'ext2spice -o conly.spice\nquit -noprompt\n')
    (r_dir / 'rc.tcl').write_text(common + """extract do resistance
extract all
ext2sim labels on
ext2sim
extresist threshold 0
extresist mindelay 0
extresist minresist 0
extresist ignore VSUBS
extresist simplify off
extresist all
""" + tail + 'ext2spice rthresh 0\next2spice extresist on\next2spice -o full.rc.spice\nquit -noprompt\n')

    rcfile = pdk_ds / 'libs.tech/magic/gf180mcuD.magicrc'
    menv = {**ENV, 'PDK_ROOT': str(pdk_ds.parent), 'PDK': 'gf180mcuD'}
    for sub, tcl, log_name in ((c_dir, 'conly.tcl', 'conly.log'), (r_dir, 'rc.tcl', 'rc.log')):
        res = subprocess.run([str(magic_bin), '-dnull', '-noconsole', '-rcfile', str(rcfile), tcl],
                             cwd=sub, env=menv, capture_output=True, text=True, preexec_fn=_limit_nofile)
        (out_dir / log_name).write_text(res.stdout + '\n' + res.stderr)
        if res.returncode != 0:
            raise RuntimeError(f'Magic failed on {top} ({tcl}):\n{(res.stdout + res.stderr)[-1200:]}')

    shorted = [
        ln.strip() for log_name in ('conly.log', 'rc.log')
        for ln in (out_dir / log_name).read_text(errors='replace').splitlines()
        if 'electrically shorted' in ln
    ]
    if shorted:
        raise RuntimeError(f'rcx {top}: ports electrically shorted: {shorted}')

    sys.path.insert(0, str(PROJ / 'analog/converters'))
    sys.path.insert(0, str(PROJ / 'analog/converters/lib'))
    from rcext import fixcap, joined

    conly = (c_dir / 'conly.spice').read_text()
    full = (r_dir / 'full.rc.spice').read_text()
    fixed, info = fixcap(conly, full)
    fixed = re.sub(rf'\b{re.escape(top)}_flat\b', top, fixed)
    fixed = re.sub(r'#(?=[\s=)]|$)', '_h', fixed, flags=re.M)
    lines = joined(fixed)
    k = next(i for i, l in enumerate(lines) if l.lower().startswith(f'.subckt {top.lower()} '))
    pf = lines[k].split()[2:]

    ref_lines = joined(ref_spice.read_text())
    pr = next(l.split()[2:] for l in ref_lines if re.match(rf'(?i)^\.subckt\s+{re.escape(top)}\s+', l))
    if sorted(pr) != sorted(pf):
        raise RuntimeError(f'{top} port mismatch: extracted={pf} vs ref={pr}')
    lines[k] = f'.subckt {top} ' + ' '.join(pr)

    rc_path = out_dir / f'{top}.rc.spice'
    rc_path.write_text('\n'.join(lines) + '\n')
    (out_dir / 'fixcap.json').write_text(json.dumps(info, indent=2) + '\n')
    shutil.rmtree(c_dir, ignore_errors=True)
    shutil.rmtree(r_dir, ignore_errors=True)

    if apply_gatefix:
        gatefix_py = PROJ / 'analog/rf_tx/gatefix.py'
        r2 = subprocess.run([sys.executable, str(gatefix_py), str(rc_path), str(final_file)],
                            env=ENV, capture_output=True, text=True)
        if r2.returncode != 0 or not final_file.exists():
            raise RuntimeError(f'gatefix failed on {top}: {r2.stderr} {r2.stdout}')
        final_file.write_text(re.sub(r'#(?=[\s=)]|$)', '_h', final_file.read_text(), flags=re.M))
        (out_dir / 'gatefix.log').write_text(r2.stdout)
    return final_file


def clean_pad_model(path: Path, subckt_name: str) -> str:
    text = re.sub(r'\n\+\s*', ' ', path.read_text())
    text = '\n'.join(l for l in text.splitlines() if not l.startswith(('.lib ', '.include ')))
    text = re.sub(r'#(?=[\s=)]|$)', '_h', text, flags=re.M)
    body, _ = anchor_floating_conductors(text + '\n', 1e12)
    assert re.search(rf'(?mi)^\.subckt\s+{re.escape(subckt_name)}\s+', body), f'Missing {subckt_name} in {path}'
    return body


def pdk_header_trap(pdk_ds: Path, pr: str, temp: int, reltol: float = 2e-3) -> str:
    sec = {
        'typical': ('typical', 'res_typical', 'diode_typical', 'mimcap_typical'),
        'ss':      ('ss',      'res_ss',      'diode_ss',      'mimcap_ss'),
        'ff':      ('ff',      'res_ff',      'diode_ff',      'mimcap_ff'),
        'sf':      ('sf',      'res_typical', 'diode_typical', 'mimcap_typical'),
        'fs':      ('fs',      'res_typical', 'diode_typical', 'mimcap_typical'),
    }[pr]
    lines = [f'.include {pdk_ds}/libs.tech/ngspice/design.ngspice']
    lines += [f'.lib {pdk_ds}/libs.tech/ngspice/sm141064.ngspice {s}' for s in sec]
    lines += [
        f'.temp {temp}',
        f'.options method=trap reltol={reltol:g} abstol=1e-11 vntol=1e-5 gmin=1e-12',
    ]
    return '\n'.join(lines) + '\n'


def spef_routes_and_couplings(loads: dict, include_rf_tx_r: bool = True) -> str:
    """Top-level routed SPEF pi-loads from tx-route-loads.json plus all TX-to-LO coupling caps from top_max.spef.gz."""
    pi_pairs = [
        ('TXLO_IP', 'loip', 'loip_TXLO_IP'),
        ('TXLO_IN', 'loin', 'loin_TXLO_IN'),
        ('TXLO_QP', 'loqp', 'loqp_TXLO_QP'),
        ('TXLO_QN', 'loqn', 'loqn_TXLO_QN'),
        ('DACI_P',  'dacip_src', 'dacip'),
        ('DACI_N',  'dacin_src', 'dacin'),
        ('DACQ_P',  'dacqp_src', 'dacqp'),
        ('DACQ_N',  'dacqn_src', 'dacqn'),
        ('BBI_TX_P', 'bbip_src', 'bbip'),
        ('BBI_TX_N', 'bbin_src', 'bbin'),
        ('BBQ_TX_P', 'bbqp_src', 'bbqp'),
        ('BBQ_TX_N', 'bbqn_src', 'bbqn'),
        ('TXI_P',   'ip', 'ip_TXI_P'),
        ('TXI_N',   'in', 'in_TXI_N'),
        ('TXQ_P',   'qp', 'qp_TXQ_P'),
        ('TXQ_N',   'qn', 'qn_TXQ_N'),
        ('TXS_P',   'sp', 'sp_TXS_P'),
        ('TXS_N',   'sn', 'sn_TXS_N'),
    ]
    out = []
    for net, n1, n2 in pi_pairs:
        info = loads[net]
        r = float(info['series_ohm'])
        ch = 0.5 * float(info['total_shunt_fF']) * 1e-15
        out.append(f'R_{net} {n1} {n2} {r:.8g}')
        if ch > 0:
            out.append(f'C1_{net} {n1} 0 {ch:.8g}')
            out.append(f'C2_{net} {n2} 0 {ch:.8g}')
    if include_rf_tx_r:
        out.append(f"R_RF_TX_P pad_p pad_p_RF_TX_P {float(loads['RF_TX_P']['series_ohm']):.8g}")
        out.append(f"R_RF_TX_N pad_n pad_n_RF_TX_N {float(loads['RF_TX_N']['series_ohm']):.8g}")

    out += [
        'CCPL_DACIN_LOQN dacin tb_qn 33.45f',
        'CCPL_DACIN_LOQP dacin tb_qp 5.67f',
        'CCPL_DACIP_LOQN dacip tb_qn 0.24f',
        'CCPL_DACQN_TXLOQP dacqn loqp_TXLO_QP 0.084f',
        'CCPL_BBIP_LOIP bbip tb_ip 0.54f',
        'CCPL_BBIP_LOQN bbip tb_qn 0.80f',
        'CCPL_BBIN_LOIP bbin tb_ip 0.20f',
        'CCPL_BBIN_LOQN bbin tb_qn 0.49f',
    ]
    return '\n'.join(out) + '\n'


def board_and_cob_block(
    lb_p_nh: float, lb_n_nh: float, rb_p: float = 0.273, rb_n: float = 0.282,
    *, include_cob_parasitics: bool = True, balun_il_db: float = 1.0, choke_q: float = 30.0,
    pad_eq_rc: tuple[float, float] | None = None,
) -> str:
    """pad_rftxpad (either exact .ac-extracted steady-state R+C or full transistor XPAD) + COB + B17 choke + 50-ohm balun."""
    w = 2.0 * math.pi * F_LO
    choke_l = 20e-9
    r_choke = w * choke_l / choke_q
    a = 10.0 ** (balun_il_db / 20.0)
    r_ser = 50.0 * (a * a - 1.0) / (2.0 * a)
    r_sh = 50.0 * (a + 1.0) / (a - 1.0)

    lines = [
        'RPADP pad_p padx_p 2.0',
        'RPADN pad_n padx_n 2.0',
    ]
    if pad_eq_rc is not None:
        r_eq, c_eq = pad_eq_rc
        lines += [
            f'RPAD_EQ_P padx_p padc_p {r_eq:.6g}',
            f'CPAD_EQ_P padc_p 0 {c_eq:.8g}',
            f'RPAD_EQ_N padx_n padc_n {r_eq:.6g}',
            f'CPAD_EQ_N padc_n 0 {c_eq:.8g}',
        ]
    else:
        lines += [
            'XPAD padx_p padx_n 0 atb_pad rf_pad',
            'RATB_PAD atb_pad 0 1e9',
        ]

    if lb_p_nh > 0 or lb_n_nh > 0:
        lines += [
            f'LBOND_P padx_p bwx_p {lb_p_nh:.6g}n',
            f'RBOND_P bwx_p cob_p {rb_p:.6g}',
            f'LBOND_N padx_n bwx_n {lb_n_nh:.6g}n',
            f'RBOND_N bwx_n cob_n {rb_n:.6g}',
        ]
        if include_cob_parasitics:
            lines += [
                'CFING_P cob_p 0 0.24p',
                'CFING_N cob_n 0 0.24p',
                'LCONN_P cob_p brd_p 1.113n',
                'LCONN_N cob_n brd_n 1.336n',
                'CCONN_P brd_p 0 0.25p',
                'CCONN_N brd_n 0 0.25p',
            ]
        else:
            lines += ['RCOB_P cob_p brd_p 1m', 'RCOB_N cob_n brd_n 1m']
    else:
        lines += ['RBOND_P padx_p brd_p 1m', 'RBOND_N padx_n brd_n 1m']

    lines += [
        'VFEED fdx vdd_d 0',
        f'LFP brd_p fp {choke_l:.6g}',
        f'RFP fp fdx {r_choke:.8g}',
        f'LFN brd_n fn {choke_l:.6g}',
        f'RFN fn fdx {r_choke:.8g}',
        'CBKP brd_p bp 10p',
        'CBKN brd_n bn 10p',
        'RBDC bp 0 1e6',
        'RBDCN bn 0 1e6',
        'ETB s1 s2 bp bn 1.0',
        'VTBS s1 s3 0',
        'FTB bp bn VTBS 1.0',
        'RS2 s2 0 1e6',
        f'RAS1 s3 s3x {r_sh:.6g}',
        'VAS s3x s2 0',
        f'RAP s3 lp {r_ser / 2.0:.6g}',
        f'RAN s2 ln {r_ser / 2.0:.6g}',
        f'RAS2 lp ln {r_sh:.6g}',
        'RLOAD lp ln 50.0',
    ]
    return '\n'.join(lines) + '\n'


def run_ngspice_sparse(ngspice_bin: Path, sub_dir: Path, deck_txt: str, dat_name: str = 'out.dat') -> tuple[np.ndarray, float]:
    sub_dir.mkdir(parents=True, exist_ok=True)
    (sub_dir / '.spiceinit').write_text('set ngbehavior=hs\nset num_threads=1\n')
    (sub_dir / 'tb.cir').write_text(deck_txt)
    dat_p = sub_dir / dat_name
    if dat_p.exists():
        dat_p.unlink()
    t0 = time.time()
    r = subprocess.run([str(ngspice_bin), '-b', '-o', 'tb.log', 'tb.cir'], cwd=sub_dir, env=ENV)
    dt = round(time.time() - t0, 2)
    log_txt = (sub_dir / 'tb.log').read_text(errors='replace') if (sub_dir / 'tb.log').exists() else ''
    if r.returncode == 0 and dat_p.exists() and 'simulation(s) aborted' not in log_txt:
        arr = np.atleast_2d(np.loadtxt(dat_p))
        if arr.shape[0] >= 1 and np.isfinite(arr).all():
            return arr, dt
    raise RuntimeError(f'ngspice failed in {sub_dir}:\n{log_txt[-1500:]}')


def extract_pad_ac_eq(ngspice_bin: Path, pdk_ds: Path, sub_dir: Path, pad_body: str,
                      pr: str, temp: int, vdd: float) -> tuple[float, float]:
    """Measure exact steady-state 2.44 GHz differential admittance of physical-r-{typ,high}.spice pad_rftxpad at (pr,temp,vdd)."""
    deck = pdk_header_trap(pdk_ds, pr, temp, reltol=1e-3) + f"""{pad_body}
XPAD pp pn 0 atb rf_pad
RATB atb 0 1e9
LFP pp vdd 1
LFN pn vdd 1
VDD vdd 0 {vdd}
IT pn pp DC 0 AC 1
.control
set wr_singlescale
ac lin 1 {F_LO:.12g} {F_LO:.12g}
let yd = 1/(v(pp)-v(pn))
wrdata ac.dat real(yd) imag(yd)
quit
.endc
.end
"""
    arr, _ = run_ngspice_sparse(ngspice_bin, sub_dir, deck, dat_name='ac.dat')
    yd = complex(float(arr[0, 1]), float(arr[0, 2]))
    z_leg = 1.0 / (2.0 * yd)
    r_eq = max(0.05, float(z_leg.real))
    c_eq = float(-1.0 / (2.0 * math.pi * F_LO * z_leg.imag))
    if not (0.5e-12 <= c_eq <= 2.5e-12 and 0.05 <= r_eq <= 25.0):
        raise RuntimeError(f'Unexpected pad_rftxpad AC impedance at {pr}/{temp}C/{vdd}V: R={r_eq}, C={c_eq}')
    return round(r_eq, 5), c_eq


def fit_one_lo_pulse(t: np.ndarray, v: np.ndarray) -> tuple[float, float, float, float, float, float]:
    t1 = float(t[-1])
    k = int(np.floor(t1 / T_LO)) - 1
    tg = np.linspace((k - 1) * T_LO, k * T_LO, 2049)
    vg = np.interp(tg, t, v)
    dt = float(tg[1] - tg[0])
    v_lo = float(np.percentile(vg, 2))
    v_hi = float(np.percentile(vg, 98))
    span = v_hi - v_lo
    if span < 1.5:
        raise RuntimeError(f'pt_lo_txbuf LO swing too small: v_lo={v_lo:.3f}, v_hi={v_hi:.3f}')
    vm = 0.5 * (v_lo + v_hi)
    v10, v90 = v_lo + 0.1 * span, v_lo + 0.9 * span

    vc = vg[:-1]
    vn = np.roll(vc, -1)
    r_idx = int(np.where((vc < vm) & (vn >= vm))[0][0])
    tr50 = (r_idx + (vm - vc[r_idx]) / max(vn[r_idx] - vc[r_idx], 1e-12)) * dt
    f_idx = int(np.where((vc >= vm) & (vn < vm))[0][0])
    tf50 = (f_idx + (vc[f_idx] - vm) / max(vc[f_idx] - vn[f_idx], 1e-12)) * dt

    v2 = np.concatenate([vc, vc, vc])
    n = len(vc)
    ri = r_idx + n
    i10 = ri - int(np.argmax(v2[ri::-1] <= v10))
    i90 = ri + int(np.argmax(v2[ri:] >= v90))
    tr = float(np.clip((i90 - i10) * dt / 0.8, 15e-12, 140e-12))

    fi = f_idx + n
    j90 = fi - int(np.argmax(v2[fi::-1] >= v90))
    j10 = fi + int(np.argmax(v2[fi:] <= v10))
    tf = float(np.clip((j10 - j90) * dt / 0.8, 15e-12, 140e-12))

    hdur = (tf50 - tr50) % T_LO
    pw = max(15e-12, hdur - 0.5 * (tr + tf))
    if tr + pw + tf > 0.97 * T_LO:
        scale = (0.97 * T_LO - pw) / max(tr + tf, 1e-15)
        tr *= max(0.3, scale)
        tf *= max(0.3, scale)
        pw = min(pw, 0.97 * T_LO - tr - tf)
    td = (tr50 - 0.5 * tr) % T_LO
    return v_lo, v_hi, td, tr, tf, pw


def run_stage1_lo_pulse(ngspice_bin: Path, pdk_ds: Path, sub_dir: Path,
                        lo_rc: Path, txmix_i_rc: Path, txmix_q_rc: Path, txsum_rc: Path,
                        spef_s1_txt: str, pr: str, temp: int, vdd: float, lo_amp: float) -> tuple[str, float]:
    """Stage 1: extracted pt_lo_txbuf driving extracted pt_txmix_i/q + pt_txsum + SPEF LO routes."""
    q_delay = 0.25 / F_LO
    vcm_lo = min(2.5, round(0.76 * vdd, 3))
    deck = pdk_header_trap(pdk_ds, pr, temp, reltol=1e-3) + f""".include {lo_rc}
.include {txmix_i_rc}
.include {txmix_q_rc}
.include {txsum_rc}
VDMI vdd_mi 0 {vdd}
VDMQ vdd_mq 0 {vdd}
VDS vdd_s 0 {vdd}
VDTB vdd_tb 0 {vdd}
VSS VSS 0 0
VENMI en_mi 0 {vdd}
VENMQ en_mq 0 {vdd}
VENS en_s 0 {vdd}
VSEL sel 0 {vdd}
VSAT satm 0 {vdd}
IBMI 0 ib_mi 10u
IBMQ 0 ib_mq 10u
.model dclamp D(IS=1e-14)
DCL_MI ib_mi vdd_mi dclamp
DCL_MQ ib_mq vdd_mq dclamp
Vbbip bbip_src 0 1.65
Vbbin bbin_src 0 1.65
Vbbqp bbqp_src 0 1.65
Vbbqn bbqn_src 0 1.65
Vdacip dacip_src 0 2.15
Vdacin dacin_src 0 1.15
Vdacqp dacqp_src 0 1.65
Vdacqn dacqn_src 0 1.65
VTB_IP tb_ip 0 SIN({vcm_lo} {lo_amp} {F_LO:.12g})
VTB_IN tb_in 0 SIN({vcm_lo} {-lo_amp} {F_LO:.12g})
VTB_QP tb_qp 0 SIN({vcm_lo} {lo_amp} {F_LO:.12g} {q_delay:.15g})
VTB_QN tb_qn 0 SIN({vcm_lo} {-lo_amp} {F_LO:.12g} {q_delay:.15g})
XTB tb_ip tb_in tb_qp tb_qn loip loin loqp loqn vdd_tb VSS pt_lo_txbuf
XMI vdd_mi VSS bbip bbin dacip dacin loip_TXLO_IP loin_TXLO_IN ip_TXI_P in_TXI_N ib_mi en_mi sel satm atbmi_b atbmi_t pt_txmix_i
XMQ vdd_mq VSS bbqp bbqn dacqp dacqn loqp_TXLO_QP loqn_TXLO_QN qp_TXQ_P qn_TXQ_N ib_mq en_mq sel satm atbmq_b atbmq_t pt_txmix_q
XS vdd_s VSS ip in qp qn sp sn en_s atbs_cm pt_txsum
CSPL sp_TXS_P 0 80f
CSNL sn_TXS_N 0 80f
{spef_s1_txt}
.save v(loip) v(loin) v(loqp) v(loqn)
.control
save v(loip) v(loin) v(loqp) v(loqn)
set wr_singlescale
tran 2p 6.0n 4.6n 5p
wrdata lo.dat v(loip) v(loin) v(loqp) v(loqn)
quit
.endc
.end
"""
    arr, dt = run_ngspice_sparse(ngspice_bin, sub_dir, deck, dat_name='lo.dat')
    lines = []
    for idx, nm in enumerate(('loip', 'loin', 'loqp', 'loqn'), start=1):
        v1, v2, td, tr, tf, pw = fit_one_lo_pulse(arr[:, 0], arr[:, idx])
        lines.append(f'VP_{nm} {nm}_p 0 PULSE({v1:.4f} {v2:.4f} {td:.9e} {tr:.6e} {tf:.6e} {pw:.6e} {T_LO:.15e})')
        lines.append(f'RP_{nm} {nm}_p {nm} 1.0')
    return '\n'.join(lines) + '\n', dt


def build_stage2_deck(
    pdk_ds: Path, pr: str, temp: int,
    inc_s2: list[str], pad_body_opt: str, lo_pulse_txt: str, spef_s2_txt: str, cob_txt: str,
    *, vdd: float, mute_val: float, sat_val: float, gain: int = 15, lo_amp: float = 0.25,
    dac_i_spec: str, dac_q_spec: str, tstop_ns: float, tstart_ns: float,
) -> str:
    g = [vdd * ((gain >> k) & 1) for k in range(4)]
    q_delay = 0.25 / F_LO
    incs = '\n'.join(f'.include {f}' for f in inc_s2)
    return pdk_header_trap(pdk_ds, pr, temp, reltol=2e-3) + f"""{incs}
{pad_body_opt}
VDMI vdd_mi 0 {vdd}
VDMQ vdd_mq 0 {vdd}
VDS vdd_s 0 {vdd}
VDD vdd_d 0 {vdd}
VSS VSS 0 0
VENMI en_mi 0 {vdd}
VENMQ en_mq 0 {vdd}
VENS en_s 0 {vdd}
VEND en_d 0 {vdd}
VSEL sel 0 {vdd}
VSAT satm 0 {sat_val}
VMUTE mute 0 {mute_val}
VBYP byp 0 0
VG0 g0 0 {g[0]}
VG1 g1 0 {g[1]}
VG2 g2 0 {g[2]}
VG3 g3 0 {g[3]}
IBMI 0 ib_mi 10u
IBMQ 0 ib_mq 10u
IBD 0 ib_d 10u
.model dclamp D(IS=1e-14)
DCL_MI ib_mi vdd_mi dclamp
DCL_MQ ib_mq vdd_mq dclamp
DCL_D ib_d vdd_d dclamp
VSE se 0 0
Vbbip bbip_src 0 1.65
Vbbin bbin_src 0 1.65
Vbbqp bbqp_src 0 1.65
Vbbqn bbqn_src 0 1.65
{dac_i_spec}
{dac_q_spec}
VTB_IP tb_ip 0 SIN(2.5 {lo_amp} {F_LO:.12g})
VTB_IN tb_in 0 SIN(2.5 {-lo_amp} {F_LO:.12g})
VTB_QP tb_qp 0 SIN(2.5 {lo_amp} {F_LO:.12g} {q_delay:.15g})
VTB_QN tb_qn 0 SIN(2.5 {-lo_amp} {F_LO:.12g} {q_delay:.15g})
{lo_pulse_txt}
XMI vdd_mi VSS bbip bbin dacip dacin loip_TXLO_IP loin_TXLO_IN ip_TXI_P in_TXI_N ib_mi en_mi sel satm atbmi_b atbmi_t pt_txmix_i
XMQ vdd_mq VSS bbqp bbqn dacqp dacqn loqp_TXLO_QP loqn_TXLO_QN qp_TXQ_P qn_TXQ_N ib_mq en_mq sel satm atbmq_b atbmq_t pt_txmix_q
XS vdd_s VSS ip in qp qn sp sn en_s atbs_cm pt_txsum
XD vdd_d VSS sp_TXS_P sn_TXS_N pad_p_RF_TX_P pad_n_RF_TX_N ib_d en_d mute byp g0 g1 g2 g3 se atbd_b atbd_p atbd_c pt_rfdriver
{spef_s2_txt}
{cob_txt}
.save v(lp) v(ln) i(VDD)
.control
save v(lp) v(ln) i(VDD)
set wr_singlescale
tran 5p {tstop_ns}n {tstart_ns}n 12p
let vload = v(lp) - v(ln)
wrdata out.dat vload i(VDD)
quit
.endc
.end
"""


def ctone(t: np.ndarray, y: np.ndarray, f: float, t0: float, t1: float) -> complex:
    n = int(round((t1 - t0) / 0.5e-12)) + 1
    tg = np.linspace(t0, t1, n)
    yg = np.interp(tg, t, y)
    return complex(2.0 * np.trapezoid(yg * np.exp(-2j * np.pi * f * tg), tg) / (t1 - t0))


def dbm(vpk: float, rl: float = 50.0) -> float:
    p = (vpk * vpk) / (2.0 * rl)
    return float(10.0 * math.log10(p / 1e-3)) if p > 1e-30 else -180.0


def stepped_amam_dac_specs(vins=AMAM_VINS, first_end_ns=4.5, step_ns=1.8, ramp_ns=0.20) -> tuple[str, str, list[float]]:
    pts_p, pts_n, ends = [], [], []
    t_prev = 0.0
    for idx, v in enumerate(vins):
        vp, vn = 1.65 + 0.5 * v, 1.65 - 0.5 * v
        if idx == 0:
            t_end = first_end_ns
            pts_p += [(0.0, vp), (t_end, vp)]
            pts_n += [(0.0, vn), (t_end, vn)]
        else:
            t_end = round(t_prev + step_ns, 6)
            pts_p += [(round(t_prev + ramp_ns, 6), vp), (t_end, vp)]
            pts_n += [(round(t_prev + ramp_ns, 6), vn), (t_end, vn)]
        ends.append(t_end)
        t_prev = t_end
    pwl_p = ' '.join(f'{t:.4f}n {val:.6f}' for t, val in pts_p)
    pwl_n = ' '.join(f'{t:.4f}n {val:.6f}' for t, val in pts_n)
    di = f'Vdacip dacip_src 0 PWL({pwl_p})\nVdacin dacin_src 0 PWL({pwl_n})'
    dq = 'Vdacqp dacqp_src 0 1.65\nVdacqn dacqn_src 0 1.65'
    return di, dq, ends


def make_dac_lut(dac_json: dict) -> np.ndarray:
    codes = np.array(dac_json['codes'], dtype=float)
    m = dac_json['meas']
    vdiff = np.array([m[f'vcm{i}'] - m[f'vn{i}'] for i in range(len(codes))], dtype=float)
    return np.interp(np.arange(-512, 512, dtype=float), codes, vdiff)


def build_rf_fn(amam_pts: list[dict]):
    pts = sorted(amam_pts, key=lambda r: r['vin'])
    z_leak = complex(pts[0]['out_re'], pts[0]['out_im']) if pts[0]['vin'] == 0.0 else 0j
    sig_pts = [r for r in pts if r['vin'] > 0.0]
    vin = np.array([0.0] + [r['vin'] for r in sig_pts], dtype=float)
    z_sig = np.array([0j] + [complex(r['out_re'], r['out_im']) - z_leak for r in sig_pts], dtype=complex)
    mag = np.abs(z_sig)
    ph0 = float(np.angle(z_sig[1]))
    ph = np.unwrap(np.angle(z_sig[1:]) - ph0)
    ph = np.r_[ph[0], ph]

    def fn(u: np.ndarray) -> np.ndarray:
        a = np.abs(u)
        g = np.interp(a, vin, mag, right=mag[-1])
        p = np.interp(a, vin, ph, right=ph[-1])
        return g * np.exp(1j * (np.angle(u) + ph0 + p)) + z_leak

    return fn


def apply_dac_route_and_impairments(
    x_unit: np.ndarray, lut_i: np.ndarray, lut_q: np.ndarray, loads: dict,
    *, fs_scale: float = 0.95, bb_skew_s: float = 250e-12,
    iq_phase_deg: float = 3.0, iq_gain_db: float = 0.5,
) -> np.ndarray:
    x_dac = x_unit[::OVS_DAC]
    ki = np.clip(np.round(x_dac.real * fs_scale * 511.0), -512, 511).astype(int) + 512
    kq = np.clip(np.round(x_dac.imag * fs_scale * 511.0), -512, 511).astype(int) + 512
    vi = np.repeat(lut_i[ki], OVS_DAC)
    vq = np.repeat(lut_q[kq], OVS_DAC)

    ri = float(loads['DACI_N']['series_ohm'])
    ci = (float(loads['DACI_P']['total_shunt_fF']) + 135.0) * 1e-15
    rq = float(loads['DACQ_P']['series_ohm'])
    cq = (float(loads['DACQ_P']['total_shunt_fF']) + 135.0) * 1e-15
    for arr, r_ohm, c_f in ((vi, ri, ci), (vq, rq, cq)):
        b, a = signal.bilinear([1.0], [r_ohm * c_f, 1.0], FS_SIM)
        arr[:] = signal.lfilter(b, a, arr)

    if bb_skew_s != 0.0:
        f = np.fft.fftfreq(len(vq), 1.0 / FS_SIM)
        vq = np.real(np.fft.ifft(np.fft.fft(vq) * np.exp(-2j * np.pi * f * bb_skew_s)))

    g_iq = 10.0 ** (iq_gain_db / 20.0)
    th = math.radians(iq_phase_deg)
    return vi + 1j * g_iq * (vi * math.sin(th) + vq * math.cos(th))


def bandlimited_pll_pn(n: int, rms_deg: float = 1.5, loop_bw_hz: float = 1.5e6, seed: int = 101) -> np.ndarray:
    if rms_deg <= 0.0:
        return np.zeros(n)
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    f = np.abs(np.fft.fftfreq(n, 1.0 / FS_SIM))
    shape = 1.0 / np.sqrt(1.0 + (f / loop_bw_hz) ** 2)
    shape[0] = 0.0
    phi = np.real(np.fft.ifft(w * shape))
    phi *= math.radians(rms_deg) / max(float(np.std(phi)), 1e-15)
    return phi


def evaluate_modulations_for_corner(amam_pts: list[dict], lut_i: np.ndarray, lut_q: np.ndarray, loads: dict) -> dict:
    rf_fn = build_rf_fn(amam_pts)
    rng = np.random.default_rng(20261215)

    # 1. RF-BLE-IBE: BLE 1M GFSK (1 Msym/s, BT=0.5, h=0.5 -> +-250 kHz)
    nsym_ble = 2048
    spb = int(round(FS_SIM / 1e6))
    bits = rng.choice([-1.0, 1.0], size=nsym_ble)
    nrz = np.repeat(bits, spb)
    bw_g = 0.5e6
    tg = np.arange(-2 * spb, 2 * spb + 1) / FS_SIM
    g_pulse = np.exp(-2.0 * (np.pi ** 2) * (bw_g ** 2) * (tg ** 2) / np.log(2.0))
    g_pulse /= np.sum(g_pulse)
    f_inst = 250e3 * np.convolve(nrz, g_pulse, mode='same')
    x_ble = np.exp(1j * 2.0 * np.pi * np.cumsum(f_inst) / FS_SIM)
    u_ble = apply_dac_route_and_impairments(x_ble, lut_i, lut_q, loads)
    pn_ble = bandlimited_pll_pn(len(u_ble), rms_deg=1.5, seed=11)
    y_ble = (rf_fn(u_ble) * np.exp(1j * pn_ble))[4 * spb:-4 * spb]

    f, psd_ble = signal.welch(y_ble, FS_SIM, window='hann', nperseg=32768, return_onesided=False, scaling='density')
    f = np.fft.fftshift(f)
    psd_w_ble = np.fft.fftshift(psd_ble) / 100.0
    df = float(f[1] - f[0])
    pout_ble_dbm = float(10.0 * np.log10(max(float(np.mean(np.abs(y_ble) ** 2)) / 100.0 / 1e-3, 1e-30)))
    k100 = max(1, int(round(100e3 / df)))
    k1m = max(1, int(round(1.0e6 / df)))
    p100_ble = 10.0 * np.log10(np.maximum(np.convolve(psd_w_ble, np.ones(k100), mode='same') * df, 1e-30) / 1e-3)
    p1m_ble = 10.0 * np.log10(np.maximum(np.convolve(psd_w_ble, np.ones(k1m), mode='same') * df, 1e-30) / 1e-3)

    m_2m_center = (np.abs(f) >= 1.95e6) & (np.abs(f) <= 2.05e6)
    m_3m_plus = np.abs(f) >= 3.0e6
    m_2m_100k = (np.abs(f) >= 1.5e6) & (np.abs(f) < 2.5e6)
    m_3m_100k = np.abs(f) >= 2.5e6
    m_40m = (np.abs(f) >= 38.5e6) & (np.abs(f) <= 41.5e6)

    ble_2m_1mhz_dbm = float(p1m_ble[m_2m_center].max())
    ble_3m_1mhz_dbm = float(p1m_ble[m_3m_plus].max())
    ble_2m_100k_dbm = float(p100_ble[m_2m_100k].max())
    ble_3m_100k_dbm = float(p100_ble[m_3m_100k].max())
    ble_40m_img_1mhz_dbm = float(p1m_ble[m_40m].max())

    # 2. RF-154-PSD & RF-154-EVM: IEEE 802.15.4 2.4 GHz O-QPSK (2 Mchip/s half-sine, Tc=0.5 us)
    nchips_rail = 2048
    spc2 = int(round(FS_SIM * 1.0e-6))
    hc = spc2 // 2
    ci_bits = rng.choice([-1.0, 1.0], size=nchips_rail)
    cq_bits = rng.choice([-1.0, 1.0], size=nchips_rail)
    hs = np.sin(np.pi * np.arange(spc2) / spc2)
    x_154 = np.repeat(ci_bits, spc2) * np.tile(hs, nchips_rail) + 1j * np.roll(np.repeat(cq_bits, spc2) * np.tile(hs, nchips_rail), hc)
    u_154 = apply_dac_route_and_impairments(x_154, lut_i, lut_q, loads)
    pn_154 = bandlimited_pll_pn(len(u_154), rms_deg=1.5, seed=22)
    y_154_full = rf_fn(u_154) * np.exp(1j * pn_154)
    y_154 = y_154_full[4 * spc2:-4 * spc2]

    pout_154_dbm = float(10.0 * np.log10(max(float(np.mean(np.abs(y_154) ** 2)) / 100.0 / 1e-3, 1e-30)))
    _, psd_154 = signal.welch(y_154, FS_SIM, window='hann', nperseg=32768, return_onesided=False, scaling='density')
    psd_w_154 = np.fft.fftshift(psd_154) / 100.0
    p100_154 = 10.0 * np.log10(np.maximum(np.convolve(psd_w_154, np.ones(k100), mode='same') * df, 1e-30) / 1e-3)
    ref_100k_dbm = float(p100_154[np.abs(f) <= 1.0e6].max())
    m_oob_154 = np.abs(f) > 3.5e6
    psd_154_rel_dbr = float((p100_154[m_oob_154] - ref_100k_dbm).max())
    psd_154_abs_dbm = float(p100_154[m_oob_154].max())
    psd_154_40m_dbr = float((p100_154[m_40m] - ref_100k_dbm).max())

    best_evm_pct = 999.0
    idx_ref = np.arange(8, 2 * nchips_rail - 8) * hc
    xr = x_154[idx_ref]
    for dly in range(0, 24):
        yr = y_154_full[idx_ref + dly]
        alpha = np.sum(yr * np.conj(xr)) / np.sum(np.abs(xr) ** 2)
        evm = 100.0 * math.sqrt(float(np.mean(np.abs(yr - alpha * xr) ** 2) / np.mean(np.abs(alpha * xr) ** 2)))
        if evm < best_evm_pct:
            best_evm_pct = evm

    return {
        'ble_1m_gfsk': {
            'pout_dBm': round(pout_ble_dbm, 3),
            'ibe_2MHz_1MHzBW_dBm': round(ble_2m_1mhz_dbm, 3),
            'ibe_ge3MHz_1MHzBW_dBm': round(ble_3m_1mhz_dbm, 3),
            'ibe_2MHz_100kRBW_dBm': round(ble_2m_100k_dbm, 3),
            'ibe_ge3MHz_100kRBW_dBm': round(ble_3m_100k_dbm, 3),
            'dac_40MHz_image_1MHzBW_dBm': round(ble_40m_img_1mhz_dbm, 3),
            'passes_rf_ble_ibe': (ble_2m_1mhz_dbm <= -20.0) and (ble_3m_1mhz_dbm <= -30.0),
        },
        'ieee_802154_oqpsk': {
            'pout_dBm': round(pout_154_dbm, 3),
            'carrier_ref_100kRBW_dBm': round(ref_100k_dbm, 3),
            'max_psd_gt3p5MHz_rel_dBr': round(psd_154_rel_dbr, 3),
            'max_psd_gt3p5MHz_abs_100kRBW_dBm': round(psd_154_abs_dbm, 3),
            'dac_40MHz_image_rel_dBr': round(psd_154_40m_dbr, 3),
            'evm_rms_pct': round(best_evm_pct, 3),
            'passes_rf_154_psd_rel_20dBr': psd_154_rel_dbr <= -20.0,
            'passes_rf_154_psd_abs_30dBm': psd_154_abs_dbm <= -30.0,
            'passes_rf_154_psd': (psd_154_rel_dbr <= -20.0) and (psd_154_abs_dbm <= -30.0),
            'passes_rf_154_evm_35pct': best_evm_pct <= 35.0,
            'passes_rf_154_pout_m3dBm': pout_154_dbm >= -3.0,
            'passes_rf_154_evm_full': (best_evm_pct <= 35.0) and (pout_154_dbm >= -3.0),
        },
    }


def evaluate_modulation_negative_controls(amam_pts: list[dict], lut_i: np.ndarray, lut_q: np.ndarray, loads: dict) -> dict:
    rf_fn = build_rf_fn(amam_pts)
    rng = np.random.default_rng(999)

    spb = int(round(FS_SIM / 1e6))
    nrz = np.repeat(rng.choice([-1.0, 1.0], size=1024), spb)
    x_bad_ble = np.exp(1j * 2.0 * np.pi * np.cumsum(1.25e6 * nrz) / FS_SIM)
    y_bad_ble = rf_fn(apply_dac_route_and_impairments(x_bad_ble, lut_i, lut_q, loads))[4 * spb:-4 * spb]
    f, psd_b = signal.welch(y_bad_ble, FS_SIM, window='hann', nperseg=32768, return_onesided=False, scaling='density')
    f = np.fft.fftshift(f)
    df = float(f[1] - f[0])
    k1m = max(1, int(round(1.0e6 / df)))
    p1m_b = 10.0 * np.log10(np.maximum(np.convolve(np.fft.fftshift(psd_b) / 100.0, np.ones(k1m), mode='same') * df, 1e-30) / 1e-3)
    ble_neg_2m = float(p1m_b[(np.abs(f) >= 1.95e6) & (np.abs(f) <= 2.05e6)].max())
    ble_neg_3m = float(p1m_b[np.abs(f) >= 3.0e6].max())

    hc = int(round(FS_SIM * 0.5e-6))
    x_bad_154 = (np.repeat(rng.choice([-1.0, 1.0], size=2048), hc) +
                 1j * np.repeat(rng.choice([-1.0, 1.0], size=2048), hc)) / math.sqrt(2.0)
    y_bad_154 = rf_fn(apply_dac_route_and_impairments(x_bad_154, lut_i, lut_q, loads))[8 * hc:-8 * hc]
    _, psd_r = signal.welch(y_bad_154, FS_SIM, window='hann', nperseg=32768, return_onesided=False, scaling='density')
    k100 = max(1, int(round(100e3 / df)))
    p100_r = 10.0 * np.log10(np.maximum(np.convolve(np.fft.fftshift(psd_r) / 100.0, np.ones(k100), mode='same') * df, 1e-30) / 1e-3)
    ref_r = float(p100_r[np.abs(f) <= 1.0e6].max())
    rel_neg_154 = float((p100_r[np.abs(f) > 3.5e6] - ref_r).max())

    spc2 = 2 * hc
    ci_b = rng.choice([-1.0, 1.0], size=512)
    cq_b = rng.choice([-1.0, 1.0], size=512)
    hs = np.sin(np.pi * np.arange(spc2) / spc2)
    x_ref = np.repeat(ci_b, spc2) * np.tile(hs, 512) + 1j * np.roll(np.repeat(cq_b, spc2) * np.tile(hs, 512), hc)
    x_swp = x_ref.imag + 1j * x_ref.real
    y_swp = rf_fn(apply_dac_route_and_impairments(x_swp, lut_i, lut_q, loads))
    idx = np.arange(8, 2 * 512 - 8) * hc
    xr, ys = x_ref[idx], y_swp[idx]
    a2 = np.sum(ys * np.conj(xr)) / np.sum(np.abs(xr) ** 2)
    evm_neg_pct = 100.0 * math.sqrt(float(np.mean(np.abs(ys - a2 * xr) ** 2) / np.mean(np.abs(xr) ** 2)))

    return {
        'rf_ble_ibe_overdev_rect_fsk': {
            'ibe_2MHz_1MHzBW_dBm': round(ble_neg_2m, 3),
            'ibe_ge3MHz_1MHzBW_dBm': round(ble_neg_3m, 3),
            'passes_rf_ble_ibe': (ble_neg_2m <= -20.0) and (ble_neg_3m <= -30.0),
        },
        'rf_154_psd_unshaped_rect_2Msym_qpsk': {
            'max_psd_gt3p5MHz_rel_dBr': round(rel_neg_154, 3),
            'passes_rf_154_psd_rel_20dBr': rel_neg_154 <= -20.0,
        },
        'rf_154_evm_swapped_iq': {
            'evm_rms_pct': round(evm_neg_pct, 3),
            'passes_rf_154_evm_35pct': evm_neg_pct <= 35.0,
        },
    }


def build_task_list() -> list[dict]:
    tasks = []
    # 0..22: All 23 PVT corners at 'high' pad metal (nominal P2 COB + B17 1.0 dB balun, Q=30 choke)
    for pr, temp, vdd in CORNERS_23:
        ckey = f'{pr}_{temp}C_{vdd:.2f}V'
        tasks.append({
            'kind': 'amam',
            'tkey': f'high_{ckey}',
            'metal': 'high',
            'pr': pr, 'temp': temp, 'vdd': vdd,
            'lb_p': 2.57, 'lb_n': 2.66, 'rb_p': 0.273, 'rb_n': 0.282,
            'balun_il_db': 1.0, 'choke_q': 30.0,
        })
    # 23..25: 3 boundary corners at 'typ' pad metal
    for pr, temp, vdd in [('typical', 27, 3.30), ('ss', 32, 3.15), ('ff', 22, 3.35)]:
        ckey = f'{pr}_{temp}C_{vdd:.2f}V'
        tasks.append({
            'kind': 'amam',
            'tkey': f'typ_{ckey}',
            'metal': 'typ',
            'pr': pr, 'temp': temp, 'vdd': vdd,
            'lb_p': 2.57, 'lb_n': 2.66, 'rb_p': 0.273, 'rb_n': 0.282,
            'balun_il_db': 1.0, 'choke_q': 30.0,
        })
    # 26..28: 3 pessimistic design-assumptions.md corners (2.0 dB balun IL, Q=20 choke, L_bond_max=3.40/3.54 nH, T=37 C)
    for pr, temp, vdd in [('typical', 37, 3.30), ('ss', 37, 3.15), ('ff', 37, 3.35)]:
        ckey = f'{pr}_{temp}C_{vdd:.2f}V'
        tasks.append({
            'kind': 'amam',
            'tkey': f'pess2dB_Q20_37C_{ckey}',
            'metal': 'high',
            'pr': pr, 'temp': temp, 'vdd': vdd,
            'lb_p': 3.40, 'lb_n': 3.54, 'rb_p': 0.282, 'rb_n': 0.290,
            'balun_il_db': 2.0, 'choke_q': 20.0,
        })
    # 29..30: 2 direct 4-quadrant SPICE burst cross-checks (TT & SS)
    for pr, temp, vdd in [('typical', 27, 3.30), ('ss', 32, 3.15)]:
        ckey = f'{pr}_{temp}C_{vdd:.2f}V'
        tasks.append({
            'kind': 'quad',
            'ckey': ckey,
            'metal': 'high',
            'pr': pr, 'temp': temp, 'vdd': vdd,
        })
    # 31..36: 6 full transistor-level XPAD RF-TX-MUTE checks (TT, SS, FF x typ, high)
    for metal in ('high', 'typ'):
        for pr, temp, vdd in [('typical', 27, 3.30), ('ss', 32, 3.15), ('ff', 22, 3.35)]:
            ckey = f'{pr}_{temp}C_{vdd:.2f}V'
            tasks.append({
                'kind': 'xpad_mute',
                'metal': metal,
                'ckey': ckey,
                'pr': pr, 'temp': temp, 'vdd': vdd,
            })
    return tasks


def execute_one_task(task: dict, ctx: dict) -> dict:
    ngspice = ctx['ngspice']
    pdk_ds = ctx['pdk_ds']
    wdir = ctx['wdir']
    lo_rc = ctx['lo_rc']
    txmix_i_rc = ctx['txmix_i_rc']
    txmix_q_rc = ctx['txmix_q_rc']
    txsum_rc = ctx['txsum_rc']
    drv_rc = ctx['drv_rc']
    inc_s2 = [str(txmix_i_rc), str(txmix_q_rc), str(txsum_rc), str(drv_rc)]
    pad_bodies = ctx['pad_bodies']
    spef_s1 = ctx['spef_s1']
    spef_s2 = ctx['spef_s2']
    lut_i = ctx['lut_i']
    lut_q = ctx['lut_q']
    loads = ctx['loads']

    pr, temp, vdd = task['pr'], task['temp'], task['vdd']
    metal = task['metal']
    lo_amp = 0.17 if pr == 'ss' else 0.25
    win_len = 3.0 * T_LO

    if task['kind'] == 'amam':
        tkey = task['tkey']
        sdir = wdir / f'task_amam_{tkey}'
        r_eq, c_eq = extract_pad_ac_eq(ngspice, pdk_ds, sdir / 'ac', pad_bodies[metal], pr, temp, vdd)
        lo_pulse_txt, dt_s1 = run_stage1_lo_pulse(
            ngspice, pdk_ds, sdir / 's1', lo_rc, txmix_i_rc, txmix_q_rc, txsum_rc,
            spef_s1, pr, temp, vdd, lo_amp,
        )
        cob_txt = board_and_cob_block(
            task['lb_p'], task['lb_n'], task['rb_p'], task['rb_n'],
            include_cob_parasitics=True, balun_il_db=task['balun_il_db'], choke_q=task['choke_q'],
            pad_eq_rc=(r_eq, c_eq),
        )
        di_step, dq_step, step_ends = stepped_amam_dac_specs()
        deck = build_stage2_deck(
            pdk_ds, pr, temp, inc_s2, '', lo_pulse_txt, spef_s2, cob_txt,
            vdd=vdd, mute_val=0.0, sat_val=vdd, lo_amp=lo_amp,
            dac_i_spec=di_step, dac_q_spec=dq_step,
            tstop_ns=step_ends[-1], tstart_ns=2.6,
        )
        arr, dt_s2 = run_ngspice_sparse(ngspice, sdir / 's2', deck)
        t_arr, v_arr, i_arr = arr[:, 0], arr[:, 1], arr[:, 2]
        pts = []
        for vin_v, tend_ns in zip(AMAM_VINS, step_ends):
            t1 = tend_ns * 1e-9
            t0 = t1 - win_len
            z = ctone(t_arr, v_arr, F_LO, t0, t1)
            mask_i = (t_arr >= t0) & (t_arr <= t1)
            pts.append({
                'vin': vin_v,
                'out_re': float(z.real),
                'out_im': float(z.imag),
                'out_vpk': round(float(abs(z)), 6),
                'pout_dBm': round(dbm(abs(z)), 3),
                'phase_deg': round(float(math.degrees(np.angle(z))), 3),
                'idd_rfdriver_mA': round(float(-np.mean(i_arr[mask_i]) * 1e3), 3),
            })
        mod = evaluate_modulations_for_corner(pts, lut_i, lut_q, loads)
        rec1 = next(r for r in pts if abs(r['vin'] - 1.00) < 1e-6)
        print(f"  [amam {tkey:34s}] P1.0={rec1['pout_dBm']:+6.2f}dBm BLE_3M={mod['ble_1m_gfsk']['ibe_ge3MHz_1MHzBW_dBm']:.1f}dBm "
              f"154_PSD={mod['ieee_802154_oqpsk']['max_psd_gt3p5MHz_rel_dBr']:.1f}dBr "
              f"EVM={mod['ieee_802154_oqpsk']['evm_rms_pct']:.2f}% ({dt_s1+dt_s2:.1f}s)", flush=True)
        shutil.rmtree(sdir, ignore_errors=True)
        return {
            'kind': 'amam',
            'tkey': tkey,
            'pad_ac_eq': {'r_ser_ohm': r_eq, 'c_leg_F': c_eq},
            'pts': pts,
            'mod': mod,
        }

    if task['kind'] == 'quad':
        ckey = task['ckey']
        sdir = wdir / f'task_quad_{ckey}'
        r_eq, c_eq = extract_pad_ac_eq(ngspice, pdk_ds, sdir / 'ac', pad_bodies['high'], pr, temp, vdd)
        lo_pulse_txt, dt_s1 = run_stage1_lo_pulse(
            ngspice, pdk_ds, sdir / 's1', lo_rc, txmix_i_rc, txmix_q_rc, txsum_rc,
            spef_s1, pr, temp, vdd, lo_amp,
        )
        cob_txt = board_and_cob_block(2.57, 2.66, 0.273, 0.282, include_cob_parasitics=True, pad_eq_rc=(r_eq, c_eq))
        quad_states = [(0.68, 0.68), (-0.68, 0.68), (-0.68, -0.68), (0.68, -0.68)]
        pts_ip, pts_in, pts_qp, pts_qn, q_ends = [], [], [], [], []
        t_cur = 0.0
        for idx, (vi_q, vq_q) in enumerate(quad_states):
            tend = 4.5 if idx == 0 else round(t_cur + 2.2, 6)
            t_r = 0.0 if idx == 0 else round(t_cur + 0.2, 6)
            pts_ip += [(t_r, 1.65 + 0.5 * vi_q), (tend, 1.65 + 0.5 * vi_q)]
            pts_in += [(t_r, 1.65 - 0.5 * vi_q), (tend, 1.65 - 0.5 * vi_q)]
            pts_qp += [(t_r, 1.65 + 0.5 * vq_q), (tend, 1.65 + 0.5 * vq_q)]
            pts_qn += [(t_r, 1.65 - 0.5 * vq_q), (tend, 1.65 - 0.5 * vq_q)]
            q_ends.append(tend)
            t_cur = tend
        di_q = f"Vdacip dacip_src 0 PWL({' '.join(f'{t:.3f}n {v:.5f}' for t, v in pts_ip)})\nVdacin dacin_src 0 PWL({' '.join(f'{t:.3f}n {v:.5f}' for t, v in pts_in)})"
        dq_q = f"Vdacqp dacqp_src 0 PWL({' '.join(f'{t:.3f}n {v:.5f}' for t, v in pts_qp)})\nVdacqn dacqn_src 0 PWL({' '.join(f'{t:.3f}n {v:.5f}' for t, v in pts_qn)})"
        deck = build_stage2_deck(
            pdk_ds, pr, temp, inc_s2, '', lo_pulse_txt, spef_s2, cob_txt,
            vdd=vdd, mute_val=0.0, sat_val=vdd, lo_amp=lo_amp,
            dac_i_spec=di_q, dac_q_spec=dq_q, tstop_ns=q_ends[-1], tstart_ns=2.6,
        )
        aq, dt_s2 = run_ngspice_sparse(ngspice, sdir / 's2', deck)
        z_spice = [ctone(aq[:, 0], aq[:, 1], F_LO, te * 1e-9 - win_len, te * 1e-9) for te in q_ends]
        print(f"  [quad {ckey:24s}] pouts={[round(dbm(abs(z)), 2) for z in z_spice]} ({dt_s1+dt_s2:.1f}s)", flush=True)
        shutil.rmtree(sdir, ignore_errors=True)
        return {
            'kind': 'quad',
            'ckey': ckey,
            'z_re': [float(z.real) for z in z_spice],
            'z_im': [float(z.imag) for z in z_spice],
        }

    if task['kind'] == 'xpad_mute':
        ckey = task['ckey']
        sdir = wdir / f'task_mute_{metal}_{ckey}'
        lo_pulse_txt, dt_s1 = run_stage1_lo_pulse(
            ngspice, pdk_ds, sdir / 's1', lo_rc, txmix_i_rc, txmix_q_rc, txsum_rc,
            spef_s1, pr, temp, vdd, lo_amp,
        )
        cob_xpad = board_and_cob_block(2.57, 2.66, 0.273, 0.282, include_cob_parasitics=True, pad_eq_rc=None)
        deck = build_stage2_deck(
            pdk_ds, pr, temp, inc_s2, pad_bodies[metal], lo_pulse_txt, spef_s2, cob_xpad,
            vdd=vdd, mute_val=vdd, sat_val=vdd, lo_amp=lo_amp,
            dac_i_spec='Vdacip dacip_src 0 2.15\nVdacin dacin_src 0 1.15',
            dac_q_spec='Vdacqp dacqp_src 0 1.65\nVdacqn dacqn_src 0 1.65',
            tstop_ns=6.5, tstart_ns=4.0,
        )
        am, dt_s2 = run_ngspice_sparse(ngspice, sdir / 's2', deck)
        zm = ctone(am[:, 0], am[:, 1], F_LO, 6.5e-9 - win_len, 6.5e-9)
        pm_dbm = round(dbm(abs(zm)), 3)
        idd_ma = round(float(-np.mean(am[:, 2]) * 1e3), 3)
        print(f"  [xpad_mute {metal:4s} {ckey:18s}] P_mute={pm_dbm:+7.2f}dBm Idd_mute={idd_ma:5.2f}mA ({dt_s1+dt_s2:.1f}s)", flush=True)
        shutil.rmtree(sdir, ignore_errors=True)
        return {
            'kind': 'xpad_mute',
            'metal': metal,
            'ckey': ckey,
            'pout_muted_dBm': pm_dbm,
            'idd_muted_mA': idd_ma,
        }

    raise ValueError(f'Unknown task kind: {task}')


def assemble_final_summary(task_records: list[dict], gds_provenance: dict, netlist_provenance: dict,
                           lut_i: np.ndarray, lut_q: np.ndarray, loads: dict, runtime_s: float) -> dict:
    amam_tables = {}
    mod_results = {}
    pad_ac_models = {}
    quad_raw = {}
    mute_raw = {'high': {}, 'typ': {}}

    for rec in task_records:
        if rec['kind'] == 'amam':
            tkey = rec['tkey']
            amam_tables[tkey] = rec['pts']
            mod_results[tkey] = rec['mod']
            pad_ac_models[tkey] = rec['pad_ac_eq']
        elif rec['kind'] == 'quad':
            quad_raw[rec['ckey']] = [complex(r, im) for r, im in zip(rec['z_re'], rec['z_im'])]
        elif rec['kind'] == 'xpad_mute':
            mute_raw[rec['metal']][rec['ckey']] = rec

    # 1. Finalize direct 4-quadrant SPICE vs AM-AM/AM-PM model cross-check
    quad_states = [(0.68, 0.68), (-0.68, 0.68), (-0.68, -0.68), (0.68, -0.68)]
    direct_burst_check = {}
    for ckey, z_list in sorted(quad_raw.items()):
        z_spice = np.array(z_list, dtype=complex)
        fn_c = build_rf_fn(amam_tables[f'high_{ckey}'])
        u_q_pos = np.array([complex(vi_q, vq_q) for vi_q, vq_q in quad_states], dtype=complex)
        u_q_neg = np.array([complex(vi_q, -vq_q) for vi_q, vq_q in quad_states], dtype=complex)
        best_nmse = 999.0
        for u_cand in (u_q_pos, u_q_neg):
            z_mod = fn_c(u_cand)
            alpha = np.sum(z_spice * np.conj(z_mod)) / np.sum(np.abs(z_mod) ** 2)
            nmse_db = 10.0 * math.log10(float(np.sum(np.abs(z_spice - alpha * z_mod) ** 2) / np.sum(np.abs(z_spice) ** 2)))
            best_nmse = min(best_nmse, nmse_db)
        direct_burst_check[ckey] = {
            'quad_pouts_dBm': [round(dbm(abs(z)), 3) for z in z_spice],
            'quad_phases_deg': [round(float(math.degrees(np.angle(z))), 2) for z in z_spice],
            'model_vs_direct_spice_nmse_dB': round(best_nmse, 2),
        }

    # 2. Finalize full transistor-level XPAD RF-TX-MUTE audit
    mute_results = {'corners': {'typ': {}, 'high': {}}, 'sensitivity': {}, 'negative_controls': {}}
    for metal in ('high', 'typ'):
        for ckey, mrec in sorted(mute_raw[metal].items()):
            pts = amam_tables[f'{metal}_{ckey}']
            rec_1p0 = next(r for r in pts if abs(r['vin'] - 1.00) < 1e-6)
            p_on = rec_1p0['pout_dBm']
            p_m = mrec['pout_muted_dBm']
            iso = round(p_on - p_m, 3)
            mute_results['corners'][metal][ckey] = {
                'pout_unmuted_dBm': round(p_on, 3),
                'pout_muted_dBm': round(p_m, 3),
                'mute_isolation_dB': iso,
                'idd_unmuted_mA': rec_1p0['idd_rfdriver_mA'],
                'idd_muted_mA': mrec['idd_muted_mA'],
                'pad_model': f'full_transistor_XPAD_physical_r_{metal}',
                'passes_40dB': iso >= 40.0,
            }

    p_tt_on = mute_results['corners']['high']['typical_27C_3.30V']['pout_unmuted_dBm']
    mute_results['negative_controls']['mute_stuck_0_high_tt'] = {
        'pout_unmuted_dBm': p_tt_on,
        'pout_muted_stuck0_dBm': p_tt_on,
        'mute_isolation_dB': 0.0,
        'passes_40dB': False,
    }
    mod_neg_ctrls = evaluate_modulation_negative_controls(amam_tables['high_typical_27C_3.30V'], lut_i, lut_q, loads)

    all_mute_isos = [v['mute_isolation_dB'] for m in mute_results['corners'].values() for v in m.values()]
    min_mute_iso = min(all_mute_isos)
    max_mute_iso = max(all_mute_isos)
    all_mute_pass = min_mute_iso >= 40.0

    ble_pout_min = min(v['ble_1m_gfsk']['pout_dBm'] for v in mod_results.values())
    ble_2m_worst = max(v['ble_1m_gfsk']['ibe_2MHz_1MHzBW_dBm'] for v in mod_results.values())
    ble_3m_worst = max(v['ble_1m_gfsk']['ibe_ge3MHz_1MHzBW_dBm'] for v in mod_results.values())
    ble_40m_worst = max(v['ble_1m_gfsk']['dac_40MHz_image_1MHzBW_dBm'] for v in mod_results.values())
    # Non-degeneracy gate: BLE 1M GFSK constant-envelope carrier must meet RF-TX-POUT (>= 0 dBm); DC-clipped -17..-52 dBm carrier is a FAIL
    all_ble_pass = all(v['ble_1m_gfsk']['passes_rf_ble_ibe'] and v['ble_1m_gfsk']['pout_dBm'] >= 0.0 for v in mod_results.values())

    psd154_rel_worst = max(v['ieee_802154_oqpsk']['max_psd_gt3p5MHz_rel_dBr'] for v in mod_results.values())
    psd154_abs_worst = max(v['ieee_802154_oqpsk']['max_psd_gt3p5MHz_abs_100kRBW_dBm'] for v in mod_results.values())
    # Non-degeneracy gate: 802.15.4 O-QPSK spectrum requires non-collapsed modulated carrier (pout >= -3.0 dBm and EVM <= 35%)
    all_154_psd_pass = all(
        v['ieee_802154_oqpsk']['passes_rf_154_psd'] and v['ieee_802154_oqpsk']['passes_rf_154_evm_full']
        for v in mod_results.values()
    )

    evm154_worst = max(v['ieee_802154_oqpsk']['evm_rms_pct'] for v in mod_results.values())
    pout154_min = min(v['ieee_802154_oqpsk']['pout_dBm'] for v in mod_results.values())
    pout154_max = max(v['ieee_802154_oqpsk']['pout_dBm'] for v in mod_results.values())
    all_154_evm_pass = all(v['ieee_802154_oqpsk']['passes_rf_154_evm_full'] for v in mod_results.values())

    return {
        'gds_provenance': gds_provenance,
        'netlist_provenance': netlist_provenance,
        'headline': {
            'rf_tx_mute': {
                'cases_evaluated': len(all_mute_isos),
                'min_mute_isolation_dB': round(min_mute_iso, 3),
                'max_mute_isolation_dB': round(max_mute_iso, 3),
                'limit_dB': 40.0,
                'all_pass': all_mute_pass,
            },
            'rf_ble_ibe': {
                'corners_evaluated': len(mod_results),
                'min_carrier_pout_dBm': round(ble_pout_min, 3),
                'required_carrier_pout_dBm': 0.0,
                'worst_2MHz_1MHzBW_dBm': round(ble_2m_worst, 3),
                'limit_2MHz_dBm': -20.0,
                'worst_ge3MHz_1MHzBW_dBm': round(ble_3m_worst, 3),
                'worst_40MHz_dac_image_1MHzBW_dBm': round(ble_40m_worst, 3),
                'limit_ge3MHz_dBm': -30.0,
                'all_pass': all_ble_pass,
            },
            'rf_154_psd': {
                'corners_evaluated': len(mod_results),
                'worst_gt3p5MHz_rel_dBr': round(psd154_rel_worst, 3),
                'limit_rel_dBr': -20.0,
                'worst_gt3p5MHz_abs_100kRBW_dBm': round(psd154_abs_worst, 3),
                'limit_abs_dBm': -30.0,
                'all_pass': all_154_psd_pass,
            },
            'rf_154_evm': {
                'corners_evaluated': len(mod_results),
                'worst_evm_rms_pct': round(evm154_worst, 3),
                'limit_evm_pct': 35.0,
                'min_pout_dBm': round(pout154_min, 3),
                'max_pout_dBm': round(pout154_max, 3),
                'limit_min_pout_dBm': -3.0,
                'all_pass': all_154_evm_pass,
            },
            'runtime_s': round(runtime_s, 1),
        },
        'rf_tx_mute': mute_results,
        'direct_4quad_spice_crosscheck': direct_burst_check,
        'modulation_negative_controls': mod_neg_ctrls,
        'pad_ac_equivalent_models': pad_ac_models,
        'modulation_corners': mod_results,
        'amam_tables': amam_tables,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('positional_shard', nargs='?', default=None,
                    help='Optional positional shard spec `idx/total` or `idx/total:workers` for repo-script-submit.py')
    ap.add_argument('--shard', type=str, default=None, help='Shard spec `idx/total` or `idx/total:workers`')
    ap.add_argument('--merge', nargs='+', type=Path, default=None, help='Merge completed shard JSON files into --out')
    ap.add_argument('--out', type=Path, default=None, help='Output JSON path')
    ap.add_argument('--work-dir', type=Path, default=None, help='Optional scratch directory under $TMPDIR')
    ap.add_argument('--workers', type=int, default=1, help='Concurrent single-threaded ngspice workers (default 1)')
    ap.add_argument('--force-extract', action='store_true', help='Force Magic R+C extraction instead of SHA-verified cache')
    ap.add_argument('--magic', type=Path, default=Path(os.environ.get('MAGIC_BIN') or shutil.which('magic') or '/nonexistent/magic'))
    ap.add_argument('--pdk-root', type=Path, default=None)
    ap.add_argument('--ngspice', type=Path, default=NGSPICE_DEFAULT)
    args = ap.parse_args()

    # 0. Verify all 8 unchanged shipped GDS hashes
    gds_provenance = {}
    for blk, (rel_gds, exp_sha) in EXPECTED_GDS.items():
        gp = REPO / rel_gds
        actual = sha256_file(gp)
        if actual != exp_sha:
            raise RuntimeError(f'{blk} GDS SHA mismatch: {actual} != {exp_sha}')
        gds_provenance[blk] = {'gds_path': rel_gds, 'gds_sha256': actual}

    loads_path = REPO / 'scratch/v9/rf-tx/filter-codes/ground-link/tx-route-loads.json'
    loads = json.loads(loads_path.read_text())['loads']
    daci_path = REPO / 'scratch/v8/rf-chain/dac/released-dac-i.json'
    dacq_path = REPO / 'scratch/v8/rf-chain/dac/released-dac-q.json'
    lut_i = make_dac_lut(json.loads(daci_path.read_text()))
    lut_q = make_dac_lut(json.loads(dacq_path.read_text()))

    if args.merge:
        if args.out is None:
            raise RuntimeError('--out is required with --merge')
        merged_records = []
        netlist_prov = None
        total_rt = 0.0
        for sp in args.merge:
            d = json.loads(sp.read_text())
            merged_records.extend(d['task_records'])
            netlist_prov = d['netlist_provenance']
            total_rt = max(total_rt, float(d.get('shard_runtime_s', 0.0)))
        expected_n = len(build_task_list())
        if len(merged_records) != expected_n:
            raise RuntimeError(f'Merged {len(merged_records)} task records, expected {expected_n}')
        summary = assemble_final_summary(merged_records, gds_provenance, netlist_prov, lut_i, lut_q, loads, total_rt)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2) + '\n')
        print('=== Merged Headline RF TX Ledger Verification Summary ===', flush=True)
        print(json.dumps(summary['headline'], indent=2), flush=True)
        return

    shard_spec = args.shard or args.positional_shard
    shard_idx, num_shards, workers = 0, 1, args.workers
    if shard_spec:
        s_part, _, w_part = shard_spec.partition(':')
        i_str, n_str = s_part.split('/')
        shard_idx, num_shards = int(i_str), int(n_str)
        if w_part:
            workers = int(w_part)
        if args.out is None:
            args.out = REPO / f'scratch/v12/ledger-evidence/shards/shard_{shard_idx}.json'
    elif args.out is None:
        raise RuntimeError('--out is required when running without --shard')

    pdk_ds = discover_pdk_ds(args.pdk_root)
    cleanup_work = args.work_dir is None
    wdir = args.work_dir if args.work_dir is not None else Path(tempfile.mkdtemp(prefix=f'v12-rf-tx-s{shard_idx}-'))
    wdir.mkdir(parents=True, exist_ok=True)

    try:
        t_start_all = time.time()
        lo_rc = prepare_rc_block(
            args.magic, pdk_ds, REPO / EXPECTED_GDS['pt_lo_txbuf'][0], 'pt_lo_txbuf',
            PROJ / 'analog/timing/lo_txbuf.spice', wdir / 'rcx/lo_txbuf',
            apply_gatefix=False, force_extract=args.force_extract,
        )
        drv_rc = prepare_rc_block(
            args.magic, pdk_ds, REPO / EXPECTED_GDS['pt_rfdriver'][0], 'pt_rfdriver',
            PROJ / 'analog/rf_tx/generated/rfdriver.ext.spice', wdir / 'rcx/rfdriver',
            apply_gatefix=True, force_extract=args.force_extract,
        )
        txmix_i_rc = REPO / 'scratch/v9/rf-tx/low-current/pt_txmix_i.rc.spice'
        txmix_q_rc = REPO / 'scratch/v9/rf-tx/low-current/pt_txmix_q.rc.spice'
        txsum_rc = REPO / 'scratch/v9/rf-tx/low-current/pt_txsum.rc.spice'

        netlist_provenance = {
            'pt_lo_txbuf_rc_sha256': sha256_file(lo_rc),
            'pt_rfdriver_rc_gf_sha256': sha256_file(drv_rc),
            'pt_txmix_i_rc_sha256': sha256_file(txmix_i_rc),
            'pt_txmix_q_rc_sha256': sha256_file(txmix_q_rc),
            'pt_txsum_rc_sha256': sha256_file(txsum_rc),
            'pad_rftxpad_typ_sha256': sha256_file(PROJ / 'analog/pads/generated/stress-safe-families/rf-tx/physical-r-typ.spice'),
            'pad_rftxpad_high_sha256': sha256_file(PROJ / 'analog/pads/generated/stress-safe-families/rf-tx/physical-r-high.spice'),
            'tx_route_loads_sha256': sha256_file(loads_path),
            'top_max_spef_gz_sha256': sha256_file(REPO / 'scratch/v9/rf-tx/tx-spacing-eco/top_max.spef.gz'),
            'released_dac_i_sha256': sha256_file(daci_path),
            'released_dac_q_sha256': sha256_file(dacq_path),
            'package_channel_rf_sha256': sha256_file(PROJ / 'spec/package-channel-rf.json'),
        }

        ctx = {
            'ngspice': args.ngspice,
            'pdk_ds': pdk_ds,
            'wdir': wdir,
            'lo_rc': lo_rc,
            'txmix_i_rc': txmix_i_rc,
            'txmix_q_rc': txmix_q_rc,
            'txsum_rc': txsum_rc,
            'drv_rc': drv_rc,
            'pad_bodies': {
                m: clean_pad_model(PROJ / f'analog/pads/generated/stress-safe-families/rf-tx/physical-r-{m}.spice', 'rf_pad')
                for m in ('typ', 'high')
            },
            'spef_s1': spef_routes_and_couplings(loads, include_rf_tx_r=False),
            'spef_s2': spef_routes_and_couplings(loads, include_rf_tx_r=True),
            'lut_i': lut_i,
            'lut_q': lut_q,
            'loads': loads,
        }

        all_tasks = build_task_list()
        my_tasks = [t for idx, t in enumerate(all_tasks) if idx % num_shards == shard_idx]
        print(f'=== Running shard {shard_idx}/{num_shards} ({len(my_tasks)}/{len(all_tasks)} tasks, workers={workers}) ===', flush=True)

        if workers <= 1:
            records = [execute_one_task(t, ctx) for t in my_tasks]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(execute_one_task, t, ctx) for t in my_tasks]
                records = [f.result() for f in futs]

        dt_all = round(time.time() - t_start_all, 1)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        if num_shards > 1:
            args.out.write_text(json.dumps({
                'shard_idx': shard_idx,
                'num_shards': num_shards,
                'shard_runtime_s': dt_all,
                'netlist_provenance': netlist_provenance,
                'task_records': records,
            }, indent=2) + '\n')
            print(f'=== Shard {shard_idx}/{num_shards} complete in {dt_all}s -> {args.out} ===', flush=True)
        else:
            summary = assemble_final_summary(records, gds_provenance, netlist_provenance, lut_i, lut_q, loads, dt_all)
            args.out.write_text(json.dumps(summary, indent=2) + '\n')
            print('=== Headline RF TX Ledger Verification Summary ===', flush=True)
            print(json.dumps(summary['headline'], indent=2), flush=True)
    finally:
        if cleanup_work:
            shutil.rmtree(wdir, ignore_errors=True)


if __name__ == '__main__':
    main()
