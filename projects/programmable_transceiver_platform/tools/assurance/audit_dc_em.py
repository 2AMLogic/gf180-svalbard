#!/usr/bin/env python3
"""Foundry 110 C continuous DC electromigration and switched-rail bottleneck auditor (GF180MCU 5LM).

  audit_dc_em.py --chip rf|wired [--pin-currents P] [--k2-ir P] [--rail-geometry P] [--temp 85|110|125] [--out report.json]
  audit_dc_em.py --show-limits

Rates every supply hook joint and every switched / high-current rail against the GF180MCU design manual section 14.2
LIFETIME limits (T0.1 > 100k h) instead of k2_hookir.py's short-life prompt-damage cap (5.6 mA/cut, 20.9 mA/um = the 85 C
DRM values x 10), and emits, per pin and per rail, the maximum safe continuous duty cycle and the current derating:

  A. Hook joints: integration/chips/<chip>/pin_currents.json (avg_ma per pin, the row's rated DC current) joined on
     "inst.pin" with the recorded k2_<chip>_ir.json of integration/killers/k2_hookir.py (joint_cuts, direct_um2).
       dc_cap_mA = joint_cuts x mA_per_cut + sqrt(direct_um2) x mA_per_um[Metal1..4]
     The metal term is k2_hookir.py's own joint model (a wire end resting on a strap carries about its width) with the
     layer-unknown minimum (the Metal1-4 row, never Metal5) and the cut term uses the single via row (Via1-5 share one
     limit, so k2's layer-less cut count is exact). EM is rated on avg_ma (pin_currents.py: 'dc_avg' unidirectional DC;
     'avg_and_rms' rows add rms_utilization for Joule heating). Pins with no joint geometry are listed, not rated.
  B. Switched / high-current rails (RAIL_*, VREG_*, VDD_LO, RF_TX_P/N, WIRE_TX_P/N): --rail-geometry JSON, a list of
     {net, layer, width_um, where, [current_ma]} narrow crossings / necks; current = current_ma, else the larger of the
     sums of the rail's source pins (VISL / VOUT*) and its loads in pin_currents.json. dc_cap_mA = width_um x mA_per_um[layer].
     Without geometry every RAIL_* net is reported at its sizing-rule design point (island_trunks.J_TARGET, 1 mA/um drawn).

  max_safe_duty_cycle = min(1, dc_cap_mA / I)   derate_factor = min(1, dc_cap_mA / I)   continuous_safe_mA = dc_cap_mA
  (a duty-cycled current is rated on its time-averaged value, the DRM's own definition of the DC limit). A net on RAIL_*
  is a switched island output and may run duty-limited; every other net is continuous when on, so over limit = FAIL.

EM LIMITS, every one from DRM 14.2 (drm_14_2_limits.json records the full fetched tables, URL and date), unidirectional,
junction temperature column selected by --temp (default 110 C):

  | element                     | DRM 14.2 row                                   | 85 C   | 110 C  | 125 C  |
  |-----------------------------|------------------------------------------------|--------|--------|--------|
  | Metal1, Metal2, Metal3, M4  | T14.3 "Metal 1-Top Metal - 1"                  | 2.09   | 1.0    | 0.67   |  mA/um
  | Metal5                      | T14.3 "MetalTop (11kA thick)"                  | 4.5    | 2.2    | 1.5    |  mA/um
  | Via1..Via5 (0.26 um)        | T14.4 "Via1/2/3/4/5 (Top via size = 0.26um)"   | 0.58   | 0.28   | 0.18   |  mA/cut
  Metal5 is the 11 kA top metal of gf180mcuD (nodeinfo MIM_2P0/METAL5; tech LEF THICKNESS 1.19 um), the row analog/pads/
  strap_capacity.py and verification/core_bias_routing/supply_ir.py already use (85 C 4.5 mA/um). The in-repo precedent
  and the 125 C column = the tech LEF DCCURRENTDENSITY (0.18 mA/cut, 0.67 / 1.5 mA/um).

LIMIT FLAGS: three limits in circulation for this audit have no support in DRM 14.2 for this stack and are NOT used:
  * 0.40 mA/cut for Via1..3 at 110 C - T14.4 has one row for all of Via1..5 (0.28 unidirectional / 0.42 bi-directional at
    110 C); 0.40 appears nowhere in the table.
  * 0.60 mA/cut for Via4 at 110 C       - no Via4-specific row exists; 0.58 is the 85 C value for every via.
  * 2.4 mA/um for Metal5 at 110 C       - that is the "MetalTop (6kA thick)" bi-directional row; this top metal is 11 kA
    and supply current is unidirectional: 2.2 mA/um.
Using the sourced, smaller values is the conservative direction; nothing here relaxes an erratum. Findings that contradict
the k2_hookir.py baseline (it rates only the HEAVY pins and against the x10 cap) are reported for the risk register.
Exit 0 PASS, 1 FAIL (any joint or rail over its continuous limit), 2 usage error.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import layer_map

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = layer_map.PROJECT_ROOT
REPO_ROOT = PROJECT_ROOT.parents[1]
DEFAULT_K2_IR = {'rf': 'scratch/v11/rf/kchecks/supply/k2_rf_ir.json', 'wired': 'scratch/v11/k-wired/supply/k2_wired_ir.json'}
TRUNKS = ('integration/assembly/island_trunks.py', 'J_TARGET')
TRUNK_LAYERS = ('Metal4', 'Metal5')
SOURCE_PINS = ('VISL', 'VOUT')
SWITCHED_PREFIX = 'RAIL_'


def load_limits(temp):
    d = json.loads((HERE / 'drm_14_2_limits.json').read_text())
    if temp not in d['temperatures_c']:
        raise SystemExit(f'--temp must be one of {d["temperatures_c"]}')
    col = str(temp)

    def sel(row):
        return d['rows'][row]['unidirectional'][col]
    return dict(temperature_c=temp, direction='unidirectional', criterion=d['source']['criterion'],
                mA_per_um={k: sel(v) for k, v in d['stack_mapping'].items() if k.startswith('Metal')},
                mA_per_cut={k: sel(v) for k, v in d['stack_mapping'].items() if k.startswith('Via')},
                effective_width_model='dc_cap_mA = joint_cuts x mA_per_cut + sqrt(direct_um2) x mA_per_um[Metal1..4] '
                                      '(k2_hookir.py joint model, layer-unknown minimum)',
                source=d['source'], unsupported_in_circulation=d['unsupported_in_circulation'], table=d)


def rate(current, cap, switched):
    """utilization / duty-cycle / derating record for one current against one continuous capacity."""
    if cap > 0:
        util = current / cap
        frac = min(1.0, cap / current) if current > 0 else 1.0
        margin = cap / current if current > 0 else None
    else:
        util, frac, margin = (None, 0.0, 0.0) if current > 0 else (0.0, 1.0, None)
    ok = util is not None and util <= 1.0 + 1e-9
    return dict(dc_cap_mA=cap, utilization=util, dc_margin=margin, derate_factor=frac,
                continuous_safe_mA=cap, max_safe_duty_cycle=frac,
                verdict='PASS' if ok else 'FAIL', duty_cycle_limited=(not ok) and switched)


def is_switched(net):
    return net.startswith(SWITCHED_PREFIX)


def audit_hooks(pc_rows, k2_rows, lim):
    by_pin = {}
    for r in k2_rows:
        if 'joint_cuts' in r and 'direct_um2' in r:
            by_pin.setdefault(r['pin'], r)
    rows, not_audited, seen = [], [], set()
    for p in pc_rows:
        if p.get('kind') != 'supply':
            continue
        key = f"{p['inst']}.{p['pin']}"
        if key in seen:
            continue
        seen.add(key)
        k = next((by_pin[x] for x in (key, key.lower()) if x in by_pin), None)
        if k is None:
            k2 = next((r for r in k2_rows if r['pin'] in (key, key.lower())), None)
            reason = 'no joint geometry (k2 status %s)' % k2.get('status') if k2 else 'no k2 joint row'
            not_audited.append(dict(pin=key, net=p['net'], avg_ma=p['avg_ma'], reason=reason))
            continue
        cut = lim['mA_per_cut']['Via1']
        cap_cuts = k['joint_cuts'] * cut
        cap_metal = math.sqrt(max(k['direct_um2'], 0.0)) * lim['mA_per_um']['Metal1']
        row = dict(pin=key, net=p['net'], switched=is_switched(p['net']), avg_ma=p['avg_ma'], rms_ma=p.get('rms_ma'),
                   em_limit=p.get('em_limit'), joint_cuts=k['joint_cuts'], direct_um2=k['direct_um2'],
                   k2_short_life_cap_mA=k.get('joint_cap_mA'), cap_cuts_mA=cap_cuts, cap_metal_mA=cap_metal)
        row.update(rate(p['avg_ma'], cap_cuts + cap_metal, row['switched']))
        cap = row['continuous_safe_mA']
        row['rms_utilization'] = p['rms_ma'] / cap if p.get('rms_ma') and cap > 0 else None
        rows.append(row)
    rows.sort(key=lambda r: (-(r['utilization'] or 0.0), r['pin']))
    return dict(rows=rows, audited=len(rows), fails=sum(r['verdict'] == 'FAIL' for r in rows), not_audited=not_audited)


def rail_current(net, pc_rows):
    def is_src(p):
        return p.get('kind') == 'supply' and p['net'] == net and str(p['pin']).startswith(SOURCE_PINS)

    def is_load(p):
        return p.get('kind') == 'supply' and p['net'] == net and not str(p['pin']).startswith(SOURCE_PINS)
    src = sum(p['avg_ma'] for p in pc_rows if is_src(p))
    load = sum(p['avg_ma'] for p in pc_rows if is_load(p))
    if src == 0 and load == 0:
        return None, None
    return max(src, load), f'pin_currents.json (source {src:g} / loads {load:g} mA, the larger)'


def audit_rails(segments, pc_rows, lim, j_target):
    rows = []
    for s in segments or []:
        cur, src = rail_current(s['net'], pc_rows)
        if s.get('current_ma') is not None:
            cur, src = s['current_ma'], 'rail_geometry.current_ma'
        if cur is None:
            rows.append(dict(kind='segment', net=s['net'], layer=s['layer'], width_um=s['width_um'], where=s.get('where'),
                             verdict='NOT RATED', reason='no current: give current_ma or add the net to pin_currents.json'))
            continue
        j = lim['mA_per_um'][s['layer']]
        row = dict(kind='segment', net=s['net'], layer=s['layer'], width_um=s['width_um'], where=s.get('where'),
                   current_ma=cur, current_source=src, switched=is_switched(s['net']), limit_mA_per_um=j)
        row.update(rate(cur, s['width_um'] * j, row['switched']))
        rows.append(row)
    with_geo = {r['net'] for r in rows if r['kind'] == 'segment'}
    for net in sorted({p['net'] for p in pc_rows if p.get('kind') == 'supply' and is_switched(p['net'])} - with_geo):
        cur, src = rail_current(net, pc_rows)
        if cur is None or j_target is None:
            continue
        per = {}
        for L in TRUNK_LAYERS:
            m = lim['mA_per_um'][L] / j_target
            per[L] = dict(limit=lim['mA_per_um'][L], margin=m, flag='ZERO MARGIN' if m <= 1.0 + 1e-9 else None)
        rows.append(dict(kind='sizing_rule_design_point', net=net, current_ma=cur, current_source=src,
                         basis=f'{TRUNKS[0]} J_TARGET = {j_target:g} mA/um drawn width (a sizing rule, not as-drawn geometry)',
                         sizing_rule_mA_per_um=j_target, per_layer=per))
    return dict(rows=rows, fails=sum(r.get('verdict') == 'FAIL' for r in rows))


def _trunk_target():
    try:
        return float(layer_map._module_literal(PROJECT_ROOT / TRUNKS[0], TRUNKS[1]))
    except layer_map.LayerMapError:
        return None


def show_limits(lim):
    d = lim['table']
    print(f"{d['source']['document']} - {d['source']['url']} (fetched {d['source']['fetched']})")
    print(f"Criterion: {d['source']['criterion']}")
    for name, row in d['rows'].items():
        print(f"{row['label']:38s} {row['unit']:12s} unidirectional 85/110/125 C: " + '/'.join(f"{row['unidirectional'][t]:g}" for t in ('85', '110', '125'))
              + '   bi-directional: ' + '/'.join(f"{row['bidirectional'][t]:g}" for t in ('85', '110', '125')))
    print('stack: ' + ', '.join(f'{k}->{v}' for k, v in d['stack_mapping'].items() if k != 'note'))
    print(d['stack_mapping']['note'])
    print_used_flags(lim)


def print_used_flags(lim):
    print(f"USED at {lim['temperature_c']} C ({lim['direction']}): " + ', '.join(f'{k} {v:g}' for k, v in lim['mA_per_um'].items())
          + ' mA/um; ' + ', '.join(f'{k} {v:g}' for k, v in lim['mA_per_cut'].items()) + ' mA/cut')
    print('LIMIT FLAGS (in circulation, NOT supported by DRM 14.2 for this stack, not used):')
    for x in lim['unsupported_in_circulation']:
        print(f"  - {x['value']}: {x['why']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--chip', choices=['rf', 'wired'])
    ap.add_argument('--pin-currents', help='default integration/chips/<chip>/pin_currents.json')
    ap.add_argument('--k2-ir', help='default ' + ' / '.join(f'{c}: {p}' for c, p in DEFAULT_K2_IR.items()))
    ap.add_argument('--rail-geometry', help='JSON list of {net, layer, width_um, where, [current_ma]} rail crossings')
    ap.add_argument('--temp', type=int, choices=[85, 110, 125], default=110, help='DRM 14.2 junction-temperature column (default 110)')
    ap.add_argument('--out', help='write the JSON report here')
    ap.add_argument('--show-limits', action='store_true', help='print the DRM 14.2 tables and the limit flags, then exit 0')
    a = ap.parse_args(argv)
    lim = load_limits(a.temp)
    if a.show_limits:
        show_limits(lim)
        return 0
    if not a.chip:
        ap.error('--chip is required')
    pc_path = Path(a.pin_currents or PROJECT_ROOT / 'integration/chips' / a.chip / 'pin_currents.json')
    k2_path = Path(a.k2_ir or REPO_ROOT / DEFAULT_K2_IR[a.chip])
    for p in (pc_path, k2_path):
        if not p.is_file():
            print(f'ERROR: input not found: {p}', file=sys.stderr)
            return 2
    pc = json.loads(pc_path.read_text())
    k2 = json.loads(k2_path.read_text())
    segs = json.loads(Path(a.rail_geometry).read_text()) if a.rail_geometry else None
    hook = audit_hooks(pc['rows'], k2['rows'], lim)
    rails = audit_rails(segs, pc['rows'], lim, _trunk_target())
    fails = hook['fails'] + rails['fails']
    rep = dict(tool='audit_dc_em.py', chip=a.chip, result='PASS' if fails == 0 else 'FAIL', fails=fails,
               inputs=dict(pin_currents=str(pc_path), k2_ir=str(k2_path), rail_geometry=a.rail_geometry,
                           rail_geometry_schema='[{net, layer: Metal1..Metal5, width_um, where, [current_ma]}]'),
               limits={k: v for k, v in lim.items() if k != 'table'}, hook=hook, rails=rails)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=1) + '\n')
    print(f"DC EM AUDIT {a.chip} @ {a.temp} C {rep['result']}: hook joints {hook['audited']} audited, {hook['fails']} over the "
          f"continuous limit, {len(hook['not_audited'])} without geometry; rails {len(rails['rows'])} rows, {rails['fails']} over")
    print_used_flags(lim)
    for r in hook['rows']:
        if r['verdict'] == 'FAIL':
            extra = f", max duty {r['max_safe_duty_cycle']:.1%}" if r['duty_cycle_limited'] else ''
            print(f"  FAIL {r['pin']} ({r['net']}) {r['avg_ma']:g} mA vs dc cap {r['dc_cap_mA']:g} mA "
                  f"({r['joint_cuts']} cuts + {r['direct_um2']:g} um2; k2 short-life cap {r['k2_short_life_cap_mA']} mA): "
                  f"derate x{r['derate_factor']:.3f}{extra}")
    for r in rails['rows']:
        if r.get('verdict') == 'FAIL':
            print(f"  FAIL {r['net']} {r['layer']} {r['width_um']:g} um ({r.get('where') or 'rail'}) {r['current_ma']:g} mA vs dc cap "
                  f"{r['dc_cap_mA']:g} mA: derate x{r['derate_factor']:.3f}, max duty {r['max_safe_duty_cycle']:.1%}")
        elif r['kind'] == 'sizing_rule_design_point':
            fl = ', '.join(f"{L} {v['flag']}" for L, v in r['per_layer'].items() if v['flag'])
            print(f"  sizing-rule design point {r['net']}: {r['current_ma']:g} mA at {r['sizing_rule_mA_per_um']:g} mA/um drawn"
                  + (f" -> {fl} at {a.temp} C" if fl else ''))
    return 0 if fails == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
