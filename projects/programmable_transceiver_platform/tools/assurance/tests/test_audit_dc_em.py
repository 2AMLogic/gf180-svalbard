"""audit_dc_em.py on synthetic pin_currents / k2 joint reports: via-cut budget, duty cycle, temperature, sourcing flags."""
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / 'audit_dc_em.py'
PROJ = HERE.parents[1]


def pin(inst, pin_, net, ma, em='dc_avg', rms=None, kind='supply'):
    r = dict(inst=inst, pin=pin_, net=net, master='m', kind=kind, avg_ma=ma, source='synthetic', em_limit=em)
    if rms is not None:
        r['rms_ma'] = rms
    return r


def joint(pin_, net='VSS', cuts=1, direct=0.11):
    return dict(pin=pin_, net=net, via='label', mA=0.0, joint_cuts=cuts, direct_um2=direct, neg=False,
                joint_cap_mA=round(5.6 * cuts + 20.9 * direct ** 0.5, 1), joint_drop_mV=0.0, status='ok')


def write(tmp_path, name, obj):
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return p


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def audit(tmp_path, rows, joints, *extra, name='r'):
    pc = write(tmp_path, f'{name}_pc.json', dict(chip='rf', rows=rows))
    ir = write(tmp_path, f'{name}_k2.json', dict(chip='rf', neg='', pins=len(joints), fails=[], rows=joints, result='PASS'))
    out = tmp_path / f'{name}_report.json'
    res = run('--chip', 'rf', '--pin-currents', str(pc), '--k2-ir', str(ir), '--out', str(out), *extra)
    assert out.is_file(), res.stdout + res.stderr
    return res, json.loads(out.read_text())


def test_via_cut_budget_violation_fails(tmp_path):
    joints = [joint('detect.VSS', cuts=1, direct=0.11)]
    res, r = audit(tmp_path, [pin('detect', 'VSS', 'VSS', 2.4)], joints)
    assert res.returncode == 1 and r['result'] == 'FAIL' and r['fails'] == 1
    row = r['hook']['rows'][0]
    assert row['verdict'] == 'FAIL' and row['duty_cycle_limited'] is False
    assert row['cap_cuts_mA'] == pytest.approx(0.28)
    assert row['cap_metal_mA'] == pytest.approx(math.sqrt(0.11) * 1.0)
    assert row['dc_cap_mA'] == pytest.approx(0.28 + math.sqrt(0.11))
    assert row['utilization'] == pytest.approx(2.4 / (0.28 + math.sqrt(0.11)))
    assert row['derate_factor'] == pytest.approx((0.28 + math.sqrt(0.11)) / 2.4)
    assert row['k2_short_life_cap_mA'] == joints[0]['joint_cap_mA'] and 'FAIL' in res.stdout


def test_duty_cycle_violation_on_a_switched_rail_fails(tmp_path):
    rows = [pin('isw_x', 'VISL', 'RAIL_x', 2.0), pin('load', 'VDD', 'RAIL_x', 2.0)]
    geo = write(tmp_path, 'rails.json', [dict(net='RAIL_x', layer='Metal4', width_um=1.0, where='trunk neck')])
    res, r = audit(tmp_path, rows, [], '--rail-geometry', str(geo))
    assert res.returncode == 1 and r['rails']['fails'] == 1
    row = r['rails']['rows'][0]
    assert row['dc_cap_mA'] == 1.0 and row['utilization'] == 2.0
    assert row['verdict'] == 'FAIL' and row['duty_cycle_limited'] is True
    assert row['max_safe_duty_cycle'] == 0.5 and row['continuous_safe_mA'] == 1.0


def test_clean_joint_passes_with_margin(tmp_path):
    res, r = audit(tmp_path, [pin('big', 'VDD', 'VDD', 5.0)], [joint('big.VDD', net='VDD', cuts=20, direct=4.0)])
    assert res.returncode == 0 and r['result'] == 'PASS'
    row = r['hook']['rows'][0]
    assert row['dc_cap_mA'] == pytest.approx(20 * 0.28 + 2.0) and row['verdict'] == 'PASS'
    assert row['max_safe_duty_cycle'] == 1.0 and row['derate_factor'] == 1.0 and row['dc_margin'] == pytest.approx(7.6 / 5.0)


def test_temperature_selects_the_drm_column(tmp_path):
    rows, joints = [pin('p', 'VSS', 'VSS', 3.0)], [joint('p.VSS', cuts=4, direct=0.81)]
    _, hot = audit(tmp_path, rows, joints, '--temp', '110', name='hot')
    _, cold = audit(tmp_path, rows, joints, '--temp', '85', name='cold')
    assert hot['hook']['rows'][0]['dc_cap_mA'] == pytest.approx(4 * 0.28 + 0.9) and hot['result'] == 'FAIL'
    assert cold['hook']['rows'][0]['dc_cap_mA'] == pytest.approx(4 * 0.58 + 0.9 * 2.09) and cold['result'] == 'PASS'


def test_metal5_uses_the_11ka_unidirectional_row_not_2p4(tmp_path):
    rows = [pin('isw_x', 'VISL', 'RAIL_x', 23.0), pin('load', 'VDD', 'RAIL_x', 23.0)]
    geo = write(tmp_path, 'rails.json', [dict(net='RAIL_x', layer='Metal5', width_um=10.0)])
    _, r = audit(tmp_path, rows, [], '--rail-geometry', str(geo), '--temp', '110')
    assert r['rails']['rows'][0]['dc_cap_mA'] == pytest.approx(22.0) and r['result'] == 'FAIL'   # 2.4 or 3.0 would pass 23 mA


def test_rail_geometry_explicit_current_for_signal_nets(tmp_path):
    geo = write(tmp_path, 'rails.json', [dict(net='RF_TX_P', layer='Metal2', width_um=1.0, where='choke feed', current_ma=37.4)])
    _, r = audit(tmp_path, [], [], '--rail-geometry', str(geo))
    row = r['rails']['rows'][0]
    assert row['current_ma'] == 37.4 and row['current_source'] == 'rail_geometry.current_ma'
    assert row['verdict'] == 'FAIL' and row['duty_cycle_limited'] is False and row['derate_factor'] == pytest.approx(1.0 / 37.4)


def test_pins_without_geometry_are_reported_not_audited(tmp_path):
    rows = [pin('host', 'VDD', 'VDD', 70.0), pin('k', 'VSS', 'VSS', 0.5), pin('nolabel', 'VSS', 'VSS', 1.0)]
    joints = [joint('k.VSS', cuts=4, direct=0.81), dict(pin='nolabel.VSS', net='VSS', status='NOINST')]
    res, r = audit(tmp_path, rows, joints)
    assert res.returncode == 0 and r['hook']['audited'] == 1 and r['hook']['fails'] == 0
    reasons = {x['pin']: x['reason'] for x in r['hook']['not_audited']}
    assert reasons == {'host.VDD': 'no k2 joint row', 'nolabel.VSS': 'no joint geometry (k2 status NOINST)'}
    assert r['rails']['rows'] == []                                     # no RAIL_* net -> no sizing-rule design point


def test_zero_capacity_joint_fails_instead_of_dividing_by_zero(tmp_path):
    res, r = audit(tmp_path, [pin('e', 'VSS', 'VSS', 0.05)], [dict(pin='e.VSS', net='VSS', via='label', mA=0.0, joint_cuts=0,
                                                                   direct_um2=0.0, neg=False, joint_cap_mA=0.0, shared_edge_um=0.28, status='edge')])
    row = r['hook']['rows'][0]
    assert res.returncode == 1 and row['verdict'] == 'FAIL' and row['utilization'] is None and row['derate_factor'] == 0.0


def test_rated_on_avg_ma_with_rms_reported(tmp_path):
    rows = [pin('pll', 'VDD', 'VREG_TX', 1.0, em='avg_and_rms', rms=1.5)]
    res, r = audit(tmp_path, rows, [joint('pll.VDD', net='VREG_TX', cuts=3, direct=0.81)])
    row = r['hook']['rows'][0]
    assert row['dc_cap_mA'] == pytest.approx(3 * 0.28 + 0.9) and row['verdict'] == 'PASS'
    assert row['rms_ma'] == 1.5 and row['rms_utilization'] == pytest.approx(1.5 / (3 * 0.28 + 0.9))


def test_limits_are_sourced_and_unsupported_values_flagged(tmp_path):
    res, r = audit(tmp_path, [], [])
    lim = r['limits']
    assert lim['mA_per_um'] == {'Metal1': 1.0, 'Metal2': 1.0, 'Metal3': 1.0, 'Metal4': 1.0, 'Metal5': 2.2}
    assert lim['mA_per_cut'] == {'Via1': 0.28, 'Via2': 0.28, 'Via3': 0.28, 'Via4': 0.28, 'Via5': 0.28}
    assert lim['source']['url'].startswith('https://gf180mcu-pdk.readthedocs.io/') and lim['source']['fetched']
    flags = ' '.join(x['value'] for x in lim['unsupported_in_circulation'])
    assert all(s in flags for s in ('0.40', '0.60', '2.4'))
    assert 'LIMIT FLAGS' in res.stdout and '0.40 mA/cut' in res.stdout
    show = run('--chip', 'rf', '--show-limits')
    assert show.returncode == 0 and 'MetalTop (11kA thick)' in show.stdout and '2.2' in show.stdout


def test_switched_rail_sizing_rule_design_point_is_reported(tmp_path):
    rows = [pin('isw_x', 'VISL', 'RAIL_x', 2.0), pin('load', 'VDD', 'RAIL_x', 2.0)]
    res, r = audit(tmp_path, rows, [])
    assert res.returncode == 0 and r['rails']['fails'] == 0
    row = r['rails']['rows'][0]
    assert row['net'] == 'RAIL_x' and row['current_ma'] == 2.0 and row['sizing_rule_mA_per_um'] == 1.0
    assert row['per_layer']['Metal4']['margin'] == pytest.approx(1.0) and row['per_layer']['Metal4']['flag'] == 'ZERO MARGIN'
    assert row['per_layer']['Metal5']['margin'] == pytest.approx(2.2) and row['per_layer']['Metal5']['flag'] is None


@pytest.mark.parametrize('chip,ir', [('rf', 'scratch/v11/rf/kchecks/supply/k2_rf_ir.json'), ('wired', 'scratch/v11/k-wired/supply/k2_wired_ir.json')])
def test_runs_on_the_recorded_v11_inputs(tmp_path, chip, ir):
    pc = PROJ / 'integration/chips' / chip / 'pin_currents.json'
    k2 = PROJ.parents[1] / ir
    if not (pc.is_file() and k2.is_file()):
        pytest.skip('recorded v11 inputs not present')
    out = tmp_path / f'{chip}.json'
    res = run('--chip', chip, '--pin-currents', str(pc), '--k2-ir', str(k2), '--out', str(out))
    r = json.loads(out.read_text())
    assert r['hook']['audited'] > 100 and r['hook']['audited'] + len(r['hook']['not_audited']) > 200
    assert (res.returncode == 1) == (r['fails'] > 0) == (r['result'] == 'FAIL')
