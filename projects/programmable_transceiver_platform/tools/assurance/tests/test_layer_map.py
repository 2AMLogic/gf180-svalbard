"""layer_map resolves the auditors' layer numbers from the repo's existing maps and refuses to run when they disagree."""
import ast
import re

import pytest

import layer_map

PROJ = layer_map.PROJECT_ROOT


def _module_literal(path, name):
    for node in ast.parse(path.read_text(), filename=str(path)).body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f'{path}: no module-level {name}')


def _k8_code_literals():
    code = _module_literal(PROJ / 'integration/killers/run_k8.py', 'KL_SCAN_CODE')
    return {k: (int(ln), int(dt)) for k, ln, dt in re.findall(r'li_(\w+)\s*=\s*L\((\d+)\s*,\s*(\d+)\)', code)}


WELL_LAYERS = {'NWELL': 'nw', 'DNWELL': 'dnw', 'LVPWELL': 'lvpw', 'COMP': 'comp', 'NPLUS': 'np', 'PPLUS': 'pp', 'CONTACT': 'cont'}


def test_well_layers_match_the_k8_baseline_literals():
    lm = layer_map.load()
    k8 = _k8_code_literals()
    for canonical, k8name in WELL_LAYERS.items():
        assert lm.layers[canonical] == k8[k8name], canonical


def test_well_layers_match_the_decap_layer_map():
    lm = layer_map.load()
    decap = _module_literal(PROJ / 'verification/digital_hardening/decap/gen_decap.py', 'L')
    for canonical in ('NWELL', 'LVPWELL', 'COMP', 'NPLUS', 'PPLUS', 'CONTACT'):
        assert lm.layers[canonical] == tuple(decap[canonical]), canonical


def test_metal_and_via_layers_match_k2_hookir():
    lm = layer_map.load()
    src = (PROJ / 'integration/killers/k2_hookir.py').read_text()
    met = dict(re.findall(r"'(M\d)':\s*(\d+)", src))
    via = dict(re.findall(r"'(V\d)':\s*(\d+)", src))
    for k, n in met.items():
        assert lm.layers[f'METAL{k[1:]}'][0] == int(n), k
    for k, n in via.items():
        assert lm.layers[f'VIA{k[1:]}'][0] == int(n), k


def test_every_layer_is_two_integers_and_provenance_is_recorded():
    lm = layer_map.load()
    for name, ld in lm.layers.items():
        assert len(ld) == 2 and all(isinstance(v, int) for v in ld), name
    assert any('cup_audit.py' in s for s in lm.sources)
    assert any('run_k8.py' in s for s in lm.sources)


def _fake_root(tmp_path, decap_nwell=(21, 0), with_k8=True):
    def put(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    put('integration/signoff/precheck/cup_audit.py', "import pya\nLAYERS = {'Nwell': (21, 0), 'DNwell': (12, 0), 'LVPwell': (204, 0), 'Comp': (22, 0),\n"
                                                    "          'Nplus': (32, 0), 'Pplus': (31, 0), 'Contact': (33, 0), 'Metal1': (34, 0), 'Via1': (35, 0),\n"
                                                    "          'Metal2': (36, 0), 'Via2': (38, 0), 'Metal3': (42, 0), 'Via3': (40, 0), 'Metal4': (46, 0),\n"
                                                    "          'Via4': (41, 0), 'Metal5': (81, 0), 'Via5': (82, 0)}\n")
    put('verification/digital_hardening/decap/gen_decap.py',
        f"L = {{'NWELL': {decap_nwell!r}, 'LVPWELL': (204, 0), 'COMP': (22, 0), 'POLY2': (30, 0), 'NPLUS': (32, 0), 'PPLUS': (31, 0), 'CONTACT': (33, 0)}}\n")
    if with_k8:
        put('integration/killers/run_k8.py', 'KL_SCAN_CODE = r"""\n    li_nw   = L(21, 0)\n    li_dnw  = L(12, 0)\n    li_lvpw = L(204, 0)\n'
                                             '    li_comp = L(22, 0)\n    li_poly = L(30, 0)\n    li_pp   = L(31, 0)\n    li_np   = L(32, 0)\n    li_cont = L(33, 0)\n"""\n')
    put('integration/killers/k2_hookir.py', "MET = {'M1': 34, 'M2': 36, 'M3': 42, 'M4': 46, 'M5': 81}; VIA = {'V1': 35, 'V2': 38, 'V3': 40, 'V4': 41}\n")
    return tmp_path


def test_agreeing_sources_resolve(tmp_path):
    lm = layer_map.load(_fake_root(tmp_path))
    assert lm.layers['NWELL'] == (21, 0) and lm.layers['DNWELL'] == (12, 0) and lm.layers['METAL5'] == (81, 0)


def test_disagreeing_source_refuses_to_run(tmp_path):
    with pytest.raises(layer_map.LayerMapError, match='NWELL'):
        layer_map.load(_fake_root(tmp_path, decap_nwell=(21, 1)))


def test_missing_source_refuses_to_run(tmp_path):
    with pytest.raises(layer_map.LayerMapError):
        layer_map.load(_fake_root(tmp_path, with_k8=False))
