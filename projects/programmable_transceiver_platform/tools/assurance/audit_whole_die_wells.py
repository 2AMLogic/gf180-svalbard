#!/usr/bin/env python3
"""Whole-die merged NWELL U DNWELL and isolated-LVPWELL tap-coverage auditor (GF180MCU, KLayout python).

  audit_whole_die_wells.py <chip-or-macro.gds> [--top CELL] [--out report.json] [--max-findings N]

Flattens the top cell (every instance, every hierarchy level, top-level shapes) and checks, with klayout.db boolean
region operations, that
  * 100 % of merged NWELL U DNWELL tubs contain a valid Ntap (COMP & NPLUS & CONTACT) overlapping the tub: a merged polygon
    is one electrical tub (NWELL and DNWELL are both n-type; touching/overlapping wells connect at the surface), and the
    tap may sit in any NWELL or DNWELL part of it, in any instance;
  * 100 % of isolated LVPWELL pockets ((LVPWELL & DNWELL) - NWELL) contain a valid Ptap (COMP & PPLUS & CONTACT)
    overlapping the pocket. LVPWELL outside DNWELL is the global P-substrate and is not an isolated pocket.
This closes run_k8.py's per-cell / PMOS-only gaps: K8 scans each direct child of pt_chip_top on its own and only rates the
NWELL polygons that hold active PMOS, so a well with no PMOS (field well, resistor / decap / guard-ring well, top-level
filler well) and a tub whose tap lives in another instance are never rated there.
An N+ / P+ area without a CONTACT is not a tap; a tap that only abuts the well edge does not count (overlap required).

Exit 0 PASS (100 % / 100 %), 1 FAIL (any untapped tub or pocket), 2 usage / environment error (missing KLayout, GDS, top
cell). Every finding is reported with its layer class, bbox and area; nothing is waived here: intentional floating wells
(e.g. the PAD-18 pad_wirepad auto-bulk wells that run_k8.py allows by cell name) show up as findings for a human to
reconcile against the K8 baseline, never relaxed by this tool. Layer numbers come from the repo's existing layer maps
(layer_map.py), never from literals in this file. A full-die run is memory heavy: send it to batch compute.
"""
import argparse
import json
import sys
from pathlib import Path

try:
    import klayout.db as db
except ImportError:   # the host python has no KLayout: run from a venv (README.md), never a host-wide install
    db = None

import layer_map

KIND_TUB = 'UNTAPPED_NWELL_DNWELL_TUB'
KIND_POCKET = 'UNTAPPED_ISO_LVPWELL_POCKET'


def region(cell, li):
    return db.Region() if li is None else db.Region(cell.begin_shapes_rec(li)).merged()


def audit(layout, top, layers):
    li = {k: layout.find_layer(*layers[k]) for k in layer_map.WELL_LAYERS}
    r = {k: region(top, li[k]) for k in layer_map.WELL_LAYERS}
    ntap = r['COMP'] & r['NPLUS'] & r['CONTACT']
    ptap = r['COMP'] & r['PPLUS'] & r['CONTACT']
    tubs = (r['NWELL'] | r['DNWELL']).merged()
    pockets = ((r['LVPWELL'] & r['DNWELL']) - r['NWELL']).merged()
    bad_tubs = tubs.not_interacting(tubs & ntap)
    bad_pockets = pockets.not_interacting(pockets & ptap)
    dbu2 = layout.dbu * layout.dbu
    findings = []
    for kind, bad in ((KIND_TUB, bad_tubs), (KIND_POCKET, bad_pockets)):
        for poly in bad.each():
            b = poly.bbox()
            findings.append(dict(kind=kind, bbox_um=[round(v * layout.dbu, 3) for v in (b.left, b.bottom, b.right, b.top)],
                                 area_um2=round(poly.area() * dbu2, 3)))
    findings.sort(key=lambda f: (-f['area_um2'], f['bbox_um']))

    def pct(total, bad):
        return 100.0 if total == 0 else round(100.0 * (total - bad) / total, 4)
    return dict(dbu=layout.dbu,
                layers_absent=[k for k in layer_map.WELL_LAYERS if li[k] is None],
                layer_shapes={k: r[k].count() for k in layer_map.WELL_LAYERS},
                ntap_count=ntap.count(), ptap_count=ptap.count(),
                tubs=dict(total=tubs.count(), untapped=bad_tubs.count()),
                pockets=dict(total=pockets.count(), untapped=bad_pockets.count()),
                coverage_pct={'NWELL_DNWELL_tubs': pct(tubs.count(), bad_tubs.count()),
                              'iso_LVPWELL_pockets': pct(pockets.count(), bad_pockets.count())},
                findings=findings)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('gds')
    ap.add_argument('--top', help='top cell name (default: the layout\'s single top cell; required when there are several)')
    ap.add_argument('--out', help='write the JSON report here')
    ap.add_argument('--max-findings', type=int, default=200, help='findings listed in detail in the report (counts are always complete)')
    a = ap.parse_args(argv)
    if db is None:
        print('ERROR: klayout.db is not importable; run from a venv with klayout installed (tools/assurance/README.md)', file=sys.stderr)
        return 2
    gds = Path(a.gds)
    if not gds.is_file():
        ap.error(f'GDS not found: {gds}')
    try:
        lm = layer_map.load()
    except layer_map.LayerMapError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 2
    layout = db.Layout()
    layout.read(str(gds))
    if a.top:
        top = layout.cell(a.top)
        if top is None:
            print(f'ERROR: top cell {a.top!r} not in {gds} (cells: {", ".join(sorted(c.name for c in layout.each_cell())[:20])})', file=sys.stderr)
            return 2
    else:
        try:
            top = layout.top_cell()
        except RuntimeError as e:
            print(f'ERROR: {e}; pass --top <cell> (candidates: {", ".join(sorted(c.name for c in layout.top_cells()))})', file=sys.stderr)
            return 2
    res = audit(layout, top, lm.layers)
    findings = res.pop('findings')
    bad = res['tubs']['untapped'] + res['pockets']['untapped']
    rep = dict(tool='audit_whole_die_wells.py', gds=str(gds), top=top.name, result='PASS' if bad == 0 else 'FAIL',
               layer_map={k: list(v) for k, v in lm.layers.items()}, layer_map_sources=list(lm.sources),
               findings=findings[:a.max_findings], findings_truncated=max(0, len(findings) - a.max_findings), **res)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=1) + '\n')
    t, p = res['tubs'], res['pockets']
    print(f"WELL TAP AUDIT top={top.name} {rep['result']}: NWELL+DNWELL tubs {t['total']} (untapped {t['untapped']}), "
          f"iso-LVPWELL pockets {p['total']} (untapped {p['untapped']}), Ntap {res['ntap_count']}, Ptap {res['ptap_count']}")
    print('layers: ' + ', '.join(f'{k} {v[0]}/{v[1]}' for k, v in lm.layers.items() if k in layer_map.WELL_LAYERS) + f" (from {lm.sources[0]})")
    if res['layers_absent']:
        print('absent in GDS (treated as empty): ' + ', '.join(res['layers_absent']))
    for f in findings[:a.max_findings]:
        print(f"  {f['kind']} bbox_um={f['bbox_um']} area_um2={f['area_um2']}")
    if rep['findings_truncated']:
        print(f"  ... {rep['findings_truncated']} more finding(s) in the report (--max-findings)")
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
