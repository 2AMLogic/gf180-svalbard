"""audit_whole_die_wells.py on synthetic GDS: clean PASS, floating NWELL FAIL, floating Iso-LVPWELL FAIL, plus controls."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'audit_whole_die_wells.py'


def run(gds, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), str(gds), *extra], capture_output=True, text=True)


def report(tmp_path, res, name='report.json'):
    p = tmp_path / name
    assert p.is_file(), res.stdout + res.stderr
    return json.loads(p.read_text())


def ntap(box, x0, y0, x1, y1, contact=True):
    box('COMP', x0, y0, x1, y1)
    box('NPLUS', x0, y0, x1, y1)
    if contact:
        box('CONTACT', x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)


def ptap(box, x0, y0, x1, y1, contact=True):
    box('COMP', x0, y0, x1, y1)
    box('PPLUS', x0, y0, x1, y1)
    if contact:
        box('CONTACT', x0 + 0.3, y0 + 0.3, x1 - 0.3, y1 - 0.3)


def nwell_ring(box, x0, y0, x1, y1, w=1.0):
    box('NWELL', x0, y0, x1, y0 + w)
    box('NWELL', x0, y1 - w, x1, y1)
    box('NWELL', x0, y0 + w, x0 + w, y1 - w)
    box('NWELL', x1 - w, y0 + w, x1, y1 - w)


def dnw_tub_with_tapped_ring(box, x0, y0, x1, y1, lvpwell=True, ptap_in=True):
    """DNWELL tub, NWELL ring with an Ntap, optional isolated LVPWELL pocket (optionally with a Ptap)."""
    box('DNWELL', x0, y0, x1, y1)
    nwell_ring(box, x0 + 1, y0 + 1, x1 - 1, y1 - 1)
    ntap(box, x0 + 1.3, (y0 + y1) / 2 - 1, x0 + 1.7, (y0 + y1) / 2 + 1)
    if lvpwell:
        px0, py0, px1, py1 = x0 + 3, y0 + 3, x1 - 3, y1 - 3
        box('LVPWELL', px0, py0, px1, py1)
        if ptap_in:
            ptap(box, (px0 + px1) / 2 - 1, (py0 + py1) / 2 - 1, (px0 + px1) / 2 + 1, (py0 + py1) / 2 + 1)


@pytest.mark.parametrize('top', ['TOP', None])
def test_clean_tapped_nwell_dnwell_and_iso_lvpwell_passes(gds_factory, tmp_path, top):
    def draw(cell, box):
        box('NWELL', 0, 0, 10, 5)                      # plain tapped NWELL
        ntap(box, 1, 1, 3, 3)
        dnw_tub_with_tapped_ring(box, 20, 0, 40, 12)                          # DNWELL + ring Ntap + tapped LVPWELL pocket
        dnw_tub_with_tapped_ring(box, 50, 0, 60, 10, lvpwell=False)           # bare DNWELL tub, tapped through its NWELL ring
        box('NWELL', 70, 0, 75, 3)               # field NWELL without any PMOS (K8 skips these)
        ntap(box, 71, 0.5, 72, 1.5)
    gds = gds_factory('clean.gds', 'TOP', draw)
    res = run(gds, *( ['--top', top] if top else []), '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 0, res.stdout + res.stderr
    r = report(tmp_path, res)
    assert r['result'] == 'PASS' and r['findings'] == []
    assert r['tubs']['total'] == 4 and r['tubs']['untapped'] == 0
    assert r['pockets']['total'] == 1 and r['pockets']['untapped'] == 0
    assert r['coverage_pct'] == {'NWELL_DNWELL_tubs': 100.0, 'iso_LVPWELL_pockets': 100.0}
    assert r['top'] == 'TOP'
    assert 'PASS' in res.stdout and 'FAIL' not in res.stdout


def test_floating_nwell_tub_fails(gds_factory, tmp_path):
    def draw(cell, box):
        box('NWELL', 0, 0, 10, 5)                 # tap not on the tub does not count
        ntap(box, 20, 20, 22, 22)
    res = run(gds_factory('float_nw.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1, res.stdout + res.stderr
    r = report(tmp_path, res)
    assert r['result'] == 'FAIL'
    assert r['tubs'] == {'total': 1, 'untapped': 1} and r['pockets'] == {'total': 0, 'untapped': 0}
    f = r['findings']
    assert len(f) == 1 and f[0]['kind'] == 'UNTAPPED_NWELL_DNWELL_TUB'
    assert f[0]['bbox_um'] == [0.0, 0.0, 10.0, 5.0] and f[0]['area_um2'] == pytest.approx(50.0)
    assert 'FAIL' in res.stdout


def test_floating_iso_lvpwell_pocket_inside_dnwell_fails(gds_factory, tmp_path):
    def draw(cell, box):
        dnw_tub_with_tapped_ring(box, 0, 0, 20, 10, ptap_in=False)           # the tub is tapped; its pocket is not
    res = run(gds_factory('float_lvpw.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1, res.stdout + res.stderr
    r = report(tmp_path, res)
    assert r['tubs'] == {'total': 1, 'untapped': 0}
    assert r['pockets'] == {'total': 1, 'untapped': 1}
    f = r['findings']
    assert len(f) == 1 and f[0]['kind'] == 'UNTAPPED_ISO_LVPWELL_POCKET'
    assert f[0]['bbox_um'] == [3.0, 3.0, 17.0, 7.0] and f[0]['area_um2'] == pytest.approx(56.0)


def test_ptap_outside_the_pocket_does_not_tap_it(gds_factory, tmp_path):
    def draw(cell, box):
        dnw_tub_with_tapped_ring(box, 0, 0, 20, 10, ptap_in=False)
        ptap(box, 25, 0, 27, 2)                                              # in the substrate, not in the isolated pocket
    res = run(gds_factory('ptap_outside.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1
    assert report(tmp_path, res)['pockets']['untapped'] == 1


def test_nplus_without_contact_is_not_a_tap(gds_factory, tmp_path):
    def draw(cell, box):
        box('NWELL', 0, 0, 10, 5)      # N+ in the tub but no CONTACT
        ntap(box, 1, 1, 3, 3, contact=False)
    res = run(gds_factory('no_cont.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1
    assert report(tmp_path, res)['tubs'] == {'total': 1, 'untapped': 1}


def test_whole_die_merge_taps_a_per_cell_floating_tub(kd, layers, tmp_path):
    """B is floating in its own cell (K8 per-cell view flags it); on the die its NWELL merges with A's tapped tub."""
    ly = kd.Layout()
    ly.dbu = 0.001
    li = {k: ly.layer(*v) for k, v in layers.items()}
    top = ly.create_cell('TOP')
    a = ly.create_cell('A')
    b = ly.create_cell('B')

    def box(cell, layer, x0, y0, x1, y1):
        cell.shapes(li[layer]).insert(kd.Box(int(x0 * 1000), int(y0 * 1000), int(x1 * 1000), int(y1 * 1000)))
    box(a, 'NWELL', 0, 0, 10, 5)
    box(a, 'COMP', 1, 1, 3, 3)
    box(a, 'NPLUS', 1, 1, 3, 3)
    box(a, 'CONTACT', 1.3, 1.3, 1.7, 1.7)
    box(b, 'NWELL', 0, 0, 10, 5)
    top.insert(kd.CellInstArray(a.cell_index(), kd.Trans(0, 0)))
    top.insert(kd.CellInstArray(b.cell_index(), kd.Trans(5000, 0)))          # B's tub overlaps A's: one merged, tapped tub
    gds = tmp_path / 'merged.gds'
    ly.write(str(gds))
    res = run(gds, '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 0, res.stdout + res.stderr
    assert report(tmp_path, res)['tubs'] == {'total': 1, 'untapped': 0}


def test_separate_floating_tub_beside_a_tapped_one_fails(gds_factory, tmp_path):
    def draw(cell, box):
        box('NWELL', 0, 0, 10, 5)
        ntap(box, 1, 1, 3, 3)
        box('NWELL', 20, 0, 30, 5)                                           # its own tub, no tap
    res = run(gds_factory('two_tubs.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1
    r = report(tmp_path, res)
    assert r['tubs'] == {'total': 2, 'untapped': 1}
    assert r['findings'][0]['bbox_um'] == [20.0, 0.0, 30.0, 5.0]


def test_tap_abutting_the_tub_edge_without_overlap_does_not_tap(gds_factory, tmp_path):
    def draw(cell, box):
        box('NWELL', 0, 0, 5, 5)                      # shares the edge x=5, no overlap
        ntap(box, 5, 2, 7, 3)
    res = run(gds_factory('abut.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1
    assert report(tmp_path, res)['tubs'] == {'total': 1, 'untapped': 1}


def test_multiple_findings_are_sorted_by_area_and_capped_in_the_list(gds_factory, tmp_path):
    def draw(cell, box):
        for i, w in enumerate((3, 9, 6)):
            box('NWELL', 20 * i, 0, 20 * i + w, 5)
    res = run(gds_factory('three.gds', 'TOP', draw), '--top', 'TOP', '--out', str(tmp_path / 'report.json'), '--max-findings', '2')
    assert res.returncode == 1
    r = report(tmp_path, res)
    assert r['tubs']['untapped'] == 3 and r['findings_truncated'] == 1
    assert [f['bbox_um'][2] - f['bbox_um'][0] for f in r['findings']] == [9.0, 6.0]


def test_unknown_top_cell_is_a_usage_error(gds_factory):
    res = run(gds_factory('x.gds', 'TOP', lambda c, b: None), '--top', 'NOPE')
    assert res.returncode == 2 and 'NOPE' not in ('', None) and 'top' in (res.stderr + res.stdout).lower()


def test_ambiguous_top_without_argument_is_a_usage_error(gds_factory):
    res = run(gds_factory('two_tops.gds', 'TOP', lambda c, b: None, extra_tops=('OTHER',)))
    assert res.returncode == 2 and '--top' in (res.stderr + res.stdout)


def test_layer_map_provenance_is_in_the_report(gds_factory, tmp_path):
    res = run(gds_factory('prov.gds', 'TOP', lambda c, b: b('NWELL', 0, 0, 1, 1)), '--top', 'TOP', '--out', str(tmp_path / 'report.json'))
    assert res.returncode == 1
    r = report(tmp_path, res)
    assert r['layer_map']['NWELL'] == [21, 0] and r['layer_map']['DNWELL'] == [12, 0] and r['layer_map']['LVPWELL'] == [204, 0]
    assert any('cup_audit.py' in s for s in r['layer_map_sources'])
