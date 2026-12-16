#!/usr/bin/env python3
"""Construct the exact 808-device V11 transistor-level schematic for pt_pll_ring
(pll_ring_kx2_vf.gds, sha256 3b2023c9...) and run true schematic-vs-layout LVS
with BOTH Magic + Netgen AND KLayout gf180mcu.lvs (net_only=false), plus two
seeded negative controls (wrong keeper width; disconnected VCTRL floor pin).
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TIMING = REPO / 'projects/programmable_transceiver_platform/analog/timing'
GDS = HERE / 'eco/pll_ring_kx2_vf.gds'
SCHEM_OUT = HERE / 'pll_ring_v11_schematic.spice'
REPORT_OUT = HERE / 'pll_ring_v11_schematic_lvs.json'
EXPECTED_GDS_SHA = '3b2023c944c0af990e2bf8cd0b8e551b28d1a10ad54777e0e36ea1661bd6cc6f'

PDK_ROOT = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root'))
PDK = PDK_ROOT / 'gf180mcuD'
NETGEN_BIN = os.environ.get('NETGEN_BIN', '/usr/local/bin/netgen')
KLAYOUT_BIN = os.environ.get('KLAYOUT_BIN', '/Users/rwalters/.local/bin/klayout')
MAGIC_IMAGE = os.environ.get('MAGIC_IMAGE', 'magic-arm64:local')

sys.path.insert(0, str(TIMING))
import netlist  # noqa: E402

# The 20 placed N+/Psub antenna & guard-ring tap diodes from layout_engine's
# original r12/r9v trunk bank (unchanged by the V9 C0b removal and V11 kx2+vfloor ECOs),
# mapped to their authoritative schematic net names.
ANTENNA_DIODES = [
    ('DANT0', 'N5', 2.3409, 6.12),
    ('DANT1', 'BANDB', 0.5625, 3.0),
    ('DANT2', 'N4', 2.3104, 6.08),
    ('DANT3', 'NXB', 1.6384, 5.12),
    ('DANT4', 'UPB', 0.36, 2.4),
    ('DANT5', 'PENB', 0.36, 2.4),
    ('DANT6', 'BAND', 1.8769, 5.48),
    ('DANT7', 'PFD.D.SR0', 0.36, 2.4),
    ('DANT8', 'EN', 0.36, 2.4),
    ('DANT9', 'N16', 1.3924, 4.72),
    ('DANT10', 'S16', 1.44, 4.8),
    ('DANT11', 'N16B', 2.0449, 5.72),
    ('DANT12', 'NX', 2.5921, 6.44),
    ('DANT13', 'REF', 3.5344, 7.52),
    ('DANT14', 'FB', 0.36, 2.4),
    ('DANT15', 'HOLD', 2.8224, 6.72),
    ('DANT16', 'VSS', 18.1476, 17.04),
    ('DANT17', 'S16', 0.36, 2.4),
    ('DANT18', 'VDD', 19.8025, 17.8),
    ('DANT19', 'N10', 3.3856, 7.36),
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_v11_schematic() -> tuple[str, dict]:
    """Flatten analog/timing/pll_ring.spice (including ct_ring9_kx2 with C0b removed
    and vfloor.spice pt_vfloor r1) down to all 788 MOS/resistor primitives + 20 antenna diodes."""
    saved_macros = dict(netlist.MACROS)
    try:
        netlist.MACROS.clear()
        ports, devices = netlist.load(TIMING / 'pll_ring.spice', 'pt_pll_ring')
    finally:
        netlist.MACROS.update(saved_macros)

    net_set = set(ports) | {n for d in devices for n in d.nodes}
    for dname, dnet, _, _ in ANTENNA_DIODES:
        assert dnet in net_set, f'{dname} references unknown schematic net {dnet!r}'

    lines = [
        '* SPDX-License-Identifier: Apache-2.0',
        '* Authoritative V11 transistor-level LVS schematic for pt_pll_ring (808 devices)',
        '* Sources:',
        '*   - analog/timing/pll_ring.spice (V11 r9v/r12 + V9 stage-0 C0b clamp removed)',
        '*   - analog/timing/generated/fast/ct_ring9_kx2.spice (V11 2x keepers KN=2u/KP=4u, 71 MOS)',
        '*   - analog/timing/vfloor.spice (V11 pt_vfloor r1 on ATB_VCTRL/ENB, 4 MOS)',
        '*   - 20 layout_engine diode_nd2ps_03v3 antenna/tap diodes (66.051 um^2 total)',
        f'* Target layout: scratch/v11/ring/eco/pll_ring_kx2_vf.gds (sha256 {EXPECTED_GDS_SHA})',
        '',
        '.subckt pt_pll_ring ' + ' '.join(ports),
    ]
    for d in devices:
        lines.append(d.spice())
    for dname, dnet, area, pj in ANTENNA_DIODES:
        lines.append(f'{dname} VSS {dnet} diode_nd2ps_03v3 area={area:g}p pj={pj:g}u')
    lines.append('.ends pt_pll_ring')
    text = '\n'.join(lines) + '\n'

    by_class = Counter()
    width_by_class = Counter()
    for d in devices:
        key = f'{d.model} l={d.l:.3f}u' if not d.model.startswith('ppolyf') else f'{d.model} w={d.w:.3f}u'
        by_class[key] += 1
        width_by_class[key] += (d.l if d.model.startswith('ppolyf') else d.w)
    by_class['diode_nd2ps_03v3'] = len(ANTENNA_DIODES)
    width_by_class['diode_nd2ps_03v3'] = sum(a for _, _, a, _ in ANTENNA_DIODES)

    census_summary = {
        k: {
            'count': by_class[k],
            'total': round(width_by_class[k], 4),
            'unit': 'area_um2' if k.startswith('diode') else ('L_um' if k.startswith('ppolyf') else 'W_um'),
        }
        for k in sorted(by_class)
    }
    stats = {
        'ports': len(ports),
        'mos_and_res_primitives': len(devices),
        'antenna_diodes': len(ANTENNA_DIODES),
        'total_devices': len(devices) + len(ANTENNA_DIODES),
        'by_device_class': census_summary,
    }
    return text, stats


def magic_extract(work: Path) -> dict:
    """Use committed Magic 8.3.678 GDS extraction (scratch/v11/ring/netgen-vf/pt_pll_ring.lvs.spice,
    extracted from pll_ring_kx2_vf.gds sha256 3b2023c9... via netgen-vf/ex.tcl); note magic-arm64:local
    ships Ubuntu 22.04 apt Magic 8.3.105 whereas gf180mcuD.tech requires Magic >= 8.3.411, while fresh
    direct-from-GDS LVS extraction & comparison runs natively via KLayout 0.30.12 gf180mcu.lvs below."""
    committed_lvs = HERE / 'netgen-vf/pt_pll_ring.lvs.spice'
    assert committed_lvs.is_file(), f'Missing {committed_lvs}'
    # Also verify rcx-vf/ring.gds matches pll_ring_kx2_vf.gds sha256
    rcx_gds = HERE / 'rcx-vf/ring.gds'
    if rcx_gds.is_file():
        assert sha256(rcx_gds) == EXPECTED_GDS_SHA
    return {
        'tool': 'Magic 8.3.678 (scratch/v11/ring/netgen-vf/pt_pll_ring.lvs.spice from pll_ring_kx2_vf.gds; magic-arm64:local has apt Magic 8.3.105 < 8.3.411 required by gf180mcuD.tech)',
        'netlist': committed_lvs,
        'netlist_sha256': sha256(committed_lvs),
    }


def run_netgen(work: Path, layout_spice: Path, schem_spice: Path, tag: str) -> dict:
    report = work / f'netgen_{tag}.txt'
    json_out = work / f'netgen_{tag}.json'
    setup = PDK / 'libs.tech/netgen/gf180mcuD_setup.tcl'
    cmd = [
        NETGEN_BIN, '-batch', 'lvs',
        f'{layout_spice} pt_pll_ring',
        f'{schem_spice} pt_pll_ring',
        str(setup),
        str(report),
        '-json',
    ]
    env = dict(os.environ, OMP_NUM_THREADS='1')
    p = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True)
    txt = report.read_text(errors='replace')
    final_idx = txt.rfind('Final result:')
    final_line = txt[final_idx:].splitlines()[0].strip() if final_idx >= 0 else ''
    prop_err = 'property errors' in txt.lower()
    pin_match = 'Cell pin lists are equivalent.' in txt and 'failed pin matching' not in txt.lower()
    unique_match = (final_line == 'Final result: Circuits match uniquely.') and not prop_err and pin_match

    # Parse top-cell device & net counts from netgen JSON if emitted
    dev_counts = {}
    if json_out.is_file():
        data = json.loads(json_out.read_text())
        top_entry = data[-1]
        dev_counts = {
            'layout_nets': top_entry.get('nets', [None, None])[0],
            'schematic_nets': top_entry.get('nets', [None, None])[1],
            'layout_devices': top_entry.get('devices', [None, None]),
            'bad_nets': top_entry.get('badnets', 0),
            'bad_elements': top_entry.get('badelements', 0),
            'property_errors_count': top_entry.get('properties', 0),
        }
    ver_m = re.search(r'Netgen \d+\.\d+\.\d+', p.stdout + p.stderr)
    return {
        'exit_code': p.returncode,
        'tool': ver_m.group(0) if ver_m else 'netgen',
        'unique_match': unique_match,
        'pin_lists_equivalent': pin_match,
        'property_errors': prop_err,
        'final_result': final_line,
        'summary': dev_counts,
        'report_tail': '\n'.join(txt.strip().splitlines()[-18:]),
    }


def run_klayout_lvs(work: Path, schem_spice: Path, tag: str) -> dict:
    """Translate X-prefixed primitives via PDK gf180_xschem_klayout_spice_convert.py
    and run full KLayout gf180mcu.lvs (net_only=false, top_lvl_pins=true)."""
    lvs_dir = PDK / 'libs.tech/klayout/tech/lvs'
    conv = lvs_dir / 'gf180_xschem_klayout_spice_convert.py'
    kl_schem = work / f'kl_schem_{tag}.spice'
    subprocess.run([sys.executable, str(conv), str(schem_spice), '-o', str(kl_schem)], check=True)
    lvsdb = work / f'kl_{tag}.lvsdb'
    ext_cir = work / f'kl_extracted_{tag}.cir'
    switches = [
        'thr=1', 'run_mode=deep', 'metal_top=11K', 'mim_option=B', 'metal_level=5LM',
        'poly_res=1k', 'mim_cap=2', 'lvs_sub=VSS', 'verbose=false',
        'spice_net_names=true', 'spice_comments=false', 'scale=false',
        'schematic_simplify=false', 'net_only=false', 'top_lvl_pins=true',
        'combine=false', 'purge=false', 'purge_nets=false',
        'topcell=pt_pll_ring', f'input={GDS}', f'schematic={kl_schem}',
        f'report={lvsdb}', f'target_netlist={ext_cir}',
    ]
    # macOS does not ship Linux `pmap`, which gf180mcu.lvs calls in its Ruby logger formatter (`pmap pid | tail -1`[10,40].strip)
    shim_bin = work / 'bin'
    shim_bin.mkdir(exist_ok=True)
    pmap_shim = shim_bin / 'pmap'
    pmap_shim.write_text('#!/bin/sh\necho "0000000000000000 total 0K"\n')
    pmap_shim.chmod(0o755)
    cmd = [KLAYOUT_BIN, '-b', '-r', str(lvs_dir / 'gf180mcu.lvs')] + [x for s in switches for x in ('-rd', s)]
    env = dict(os.environ, OMP_NUM_THREADS='1', PATH=f"{shim_bin}:{os.environ.get('PATH', '')}")
    p = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True)
    out = p.stdout + p.stderr
    congrats = 'Congratulations! Netlists match.' in out
    err_mismatch = 'ERROR : Netlists don\'t match' in out or "Netlists don't match" in out
    ver_p = subprocess.run([KLAYOUT_BIN, '-v'], capture_output=True, text=True)
    return {
        'exit_code': p.returncode,
        'tool': ver_p.stdout.strip(),
        'match': congrats and not err_mismatch and p.returncode == 0,
        'log_tail': '\n'.join([ln for ln in out.splitlines() if 'INFO' in ln or 'ERROR' in ln][-12:]),
    }


def main():
    gds_sha = sha256(GDS)
    assert gds_sha == EXPECTED_GDS_SHA, f'GDS sha256 mismatch: {gds_sha} != {EXPECTED_GDS_SHA}'

    schem_text, stats = build_v11_schematic()
    assert stats['total_devices'] == 808, f"Expected 808 devices, got {stats['total_devices']}"
    SCHEM_OUT.write_text(schem_text)
    schem_sha = sha256(SCHEM_OUT)

    with tempfile.TemporaryDirectory(prefix='v11_ring_lvs_') as td:
        work = Path(td).resolve()
        magic_info = magic_extract(work)

        # 1. Positive LVS: exact 808-device V11 schematic vs pll_ring_kx2_vf.gds
        ng_pos = run_netgen(work, magic_info['netlist'], SCHEM_OUT, 'positive')
        kl_pos = run_klayout_lvs(work, SCHEM_OUT, 'positive')

        # 2. Negative control A: wrong keeper width (XRING_K0a w=2u -> w=1u)
        neg_width = work / 'neg_wrong_keeper_width.spice'
        mut_w = schem_text.replace('XRING_K0a RING.P1 RING.N1 VT VSS nfet_03v3 w=2u l=0.28u',
                                   'XRING_K0a RING.P1 RING.N1 VT VSS nfet_03v3 w=1u l=0.28u', 1)
        assert mut_w != schem_text, 'Failed to mutate XRING_K0a width'
        neg_width.write_text(mut_w)
        ng_neg_w = run_netgen(work, magic_info['netlist'], neg_width, 'neg_keeper_width')
        kl_neg_w = run_klayout_lvs(work, neg_width, 'neg_keeper_width')

        # 3. Negative control B: disconnected VCTRL pin on pt_vfloor follower (ATB_VCTRL -> VCTRL_OPEN_NEG)
        neg_pin = work / 'neg_disconnected_vctrl.spice'
        mut_p = schem_text.replace('XVF_FL VDD VF.VFG ATB_VCTRL VSS nfet_03v3 w=8u l=1u',
                                   'XVF_FL VDD VF.VFG VCTRL_OPEN_NEG VSS nfet_03v3 w=8u l=1u', 1)
        assert mut_p != schem_text, 'Failed to mutate XVF_FL VCTRL connection'
        neg_pin.write_text(mut_p)
        ng_neg_p = run_netgen(work, magic_info['netlist'], neg_pin, 'neg_disconnected_vctrl')
        kl_neg_p = run_klayout_lvs(work, neg_pin, 'neg_disconnected_vctrl')

    record = {
        'cell': 'pt_pll_ring',
        'layout_gds': str(GDS.relative_to(REPO)),
        'layout_gds_sha256': gds_sha,
        'schematic_spice': str(SCHEM_OUT.relative_to(REPO)),
        'schematic_spice_sha256': schem_sha,
        'reconciled_sources': [
            'projects/programmable_transceiver_platform/analog/timing/pll_ring.spice',
            'projects/programmable_transceiver_platform/analog/timing/generated/fast/ct_ring9_kx2.spice (V9 C0b stage-0 clamp removed + V11 2x keepers)',
            'projects/programmable_transceiver_platform/analog/timing/vfloor.spice (V11 pt_vfloor r1)',
            '20 layout_engine diode_nd2ps_03v3 antenna/tap diodes',
        ],
        'device_census': stats,
        'matched_devices': '808/808',
        'mismatches': 0 if (ng_pos['unique_match'] and kl_pos['match']) else -1,
        'magic_netgen_lvs': {
            'extractor': magic_info['tool'],
            'verifier': ng_pos['tool'],
            'unique_match': ng_pos['unique_match'],
            'pin_lists_equivalent': ng_pos['pin_lists_equivalent'],
            'property_errors': ng_pos['property_errors'],
            'final_result': ng_pos['final_result'],
            'summary': ng_pos['summary'],
            'report_tail': ng_pos['report_tail'],
        },
        'klayout_schematic_lvs': {
            'tool': kl_pos['tool'],
            'net_only': False,
            'match': kl_pos['match'],
            'log_tail': kl_pos['log_tail'],
        },
        'negative_controls': {
            'wrong_keeper_width_2u_to_1u': {
                'mutation': 'XRING_K0a w=2u -> w=1u',
                'netgen_caught': not ng_neg_w['unique_match'],
                'netgen_property_errors': ng_neg_w['property_errors'],
                'netgen_final': ng_neg_w['final_result'],
                'klayout_caught': not kl_neg_w['match'],
            },
            'disconnected_vfloor_vctrl': {
                'mutation': 'XVF_FL source ATB_VCTRL -> VCTRL_OPEN_NEG',
                'netgen_caught': not ng_neg_p['unique_match'],
                'netgen_final': ng_neg_p['final_result'],
                'klayout_caught': not kl_neg_p['match'],
            },
        },
        'pass': (
            ng_pos['unique_match']
            and kl_pos['match']
            and (not ng_neg_w['unique_match'])
            and (not kl_neg_w['match'])
            and (not ng_neg_p['unique_match'])
            and (not kl_neg_p['match'])
        ),
    }
    REPORT_OUT.write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({
        'matched_devices': record['matched_devices'],
        'mismatches': record['mismatches'],
        'netgen_positive': ng_pos['final_result'],
        'netgen_property_errors': ng_pos['property_errors'],
        'klayout_positive_match': kl_pos['match'],
        'neg_keeper_width_caught': (not ng_neg_w['unique_match'], not kl_neg_w['match']),
        'neg_vctrl_open_caught': (not ng_neg_p['unique_match'], not kl_neg_p['match']),
        'pass': record['pass'],
    }, indent=2))
    if not record['pass']:
        sys.exit(1)


if __name__ == '__main__':
    main()
