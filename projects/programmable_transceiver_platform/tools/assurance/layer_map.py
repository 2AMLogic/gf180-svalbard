#!/usr/bin/env python3
"""Layer numbers for the assurance auditors, resolved from the repo's existing layer maps (none is hard-coded here).

Every map the repo already ships is read without importing it (ast / regex, so no KLayout, no file reads, no side effects):

  integration/signoff/precheck/cup_audit.py          LAYERS          primary: the signoff precheck map (FEOL + BEOL, complete)
  verification/digital_hardening/decap/gen_decap.py  L               'gf180mcu klayout layer map (tech/gf180mcu.lyp)'
  integration/killers/run_k8.py                      KL_SCAN_CODE    li_* = L(l, d) literals of the K8 well-tap baseline
  integration/killers/k2_hookir.py                   MET / VIA       metal / via numbers of the K2 hook-joint baseline

load() returns canonical names -> (layer, datatype) and raises LayerMapError when a source is missing, when a required layer
is absent from the primary map, or when two maps disagree on a shared layer: an auditor must not run on a drifted map.
"""
import ast
import re
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[1]

PRIMARY = ('integration/signoff/precheck/cup_audit.py', 'LAYERS')
DECAP = ('verification/digital_hardening/decap/gen_decap.py', 'L')
K8 = ('integration/killers/run_k8.py', 'KL_SCAN_CODE')
K2 = ('integration/killers/k2_hookir.py', None)

SYNONYMS = {'NWELL': ('NWELL', 'NW'), 'DNWELL': ('DNWELL', 'DNW'), 'LVPWELL': ('LVPWELL', 'LVPW'), 'COMP': ('COMP',),
            'NPLUS': ('NPLUS', 'NP'), 'PPLUS': ('PPLUS', 'PP'), 'CONTACT': ('CONTACT', 'CONT'), 'POLY2': ('POLY2', 'POLY')}
SYNONYMS.update({f'METAL{i}': (f'METAL{i}',) for i in range(1, 6)})
SYNONYMS.update({f'VIA{i}': (f'VIA{i}',) for i in range(1, 6)})
WELL_LAYERS = ('NWELL', 'DNWELL', 'LVPWELL', 'COMP', 'NPLUS', 'PPLUS', 'CONTACT')


class LayerMapError(RuntimeError):
    pass


@dataclass(frozen=True)
class LayerMap:
    layers: dict
    sources: tuple

    def __getitem__(self, name):
        return self.layers[name]

    def __iter__(self):
        return iter(self.layers)

    def __len__(self):
        return len(self.layers)

    def __contains__(self, name):
        return name in self.layers

    def keys(self):
        return self.layers.keys()

    def items(self):
        return self.layers.items()

    def values(self):
        return self.layers.values()


def _canonical(key):
    k = key.upper()
    for name, spellings in SYNONYMS.items():
        if k in spellings:
            return name
    return None


def _normalize(d, where):
    out = {}
    for k, v in d.items():
        c = _canonical(k)
        if c is None:
            continue
        try:
            ld = tuple(int(x) for x in v)
        except TypeError:
            raise LayerMapError(f'{where}: layer {k!r} is not a (layer, datatype) pair: {v!r}')
        if len(ld) != 2:
            raise LayerMapError(f'{where}: layer {k!r} is not a (layer, datatype) pair: {v!r}')
        out[c] = ld
    return out


def _module_literal(path, name):
    if not path.is_file():
        raise LayerMapError(f'{path}: missing (part of the repo layer-map sources)')
    try:
        tree = ast.parse(path.read_text(), filename=str(path))
    except SyntaxError as e:
        raise LayerMapError(f'{path}: cannot parse ({e})')
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            try:
                return ast.literal_eval(node.value)
            except ValueError as e:
                raise LayerMapError(f'{path}: {name} is not a literal ({e})')
    raise LayerMapError(f'{path}: no module-level `{name} = {{...}}`')


def _k8_literals(path):
    code = _module_literal(path, K8[1])
    return {m.group(1): (int(m.group(2)), int(m.group(3))) for m in re.finditer(r'li_(\w+)\s*=\s*L\((\d+)\s*,\s*(\d+)\)', code)}


def _k2_literals(path):
    if not path.is_file():
        raise LayerMapError(f'{path}: missing (part of the repo layer-map sources)')
    src = path.read_text()
    out = {}
    for short, kind in (('MET', 'METAL'), ('VIA', 'VIA')):
        m = re.search(r'\b' + short + r"\s*=\s*\{([^}]*)\}", src)
        if not m:
            raise LayerMapError(f'{path}: no `{short} = {{...}}` layer dict')
        out.update({kind + k: (int(n), 0) for k, n in re.findall(r"'([MV]\d)'\s*:\s*(\d+)", m.group(1))})
    return out


def _disagree(a, b, where_a, where_b):
    return [f'{k}: {a[k]} in {where_a} vs {b[k]} in {where_b}' for k in sorted(set(a) & set(b)) if a[k] != b[k]]


def load(project_root=None):
    """LayerMap for the repo's GF180MCU 5LM stack; project_root defaults to the platform directory this tool lives in."""
    root = Path(project_root) if project_root else PROJECT_ROOT

    def rel(spec):
        return root / spec[0]
    primary = _normalize(_module_literal(rel(PRIMARY), PRIMARY[1]), PRIMARY[0])
    missing = [k for k in WELL_LAYERS if k not in primary]
    if missing:
        raise LayerMapError(f'{PRIMARY[0]}: required layer(s) absent: {", ".join(missing)}')
    checks = ((_normalize(_module_literal(rel(DECAP), DECAP[1]), DECAP[0]), DECAP[0]),
              (_normalize(_k8_literals(rel(K8)), K8[0]), K8[0]),
              (_k2_literals(rel(K2)), K2[0]))
    problems = []
    for other, where in checks:
        problems += _disagree(primary, other, PRIMARY[0], where)
    if problems:
        raise LayerMapError('the repo layer maps disagree: ' + '; '.join(problems))
    return LayerMap(layers=dict(primary), sources=(f'{PRIMARY[0]}:{PRIMARY[1]}', f'{DECAP[0]}:{DECAP[1]}',
                                                   f'{K8[0]}:{K8[1]}', f'{K2[0]}:MET/VIA'))


if __name__ == '__main__':
    import sys
    try:
        lm = load(sys.argv[1] if len(sys.argv) > 1 else None)
    except LayerMapError as e:
        print(f'LAYER MAP ERROR: {e}')
        sys.exit(2)
    for k, v in lm.layers.items():
        print(f'{k:10s} {v[0]}/{v[1]}')
    print('sources:', ', '.join(lm.sources))
