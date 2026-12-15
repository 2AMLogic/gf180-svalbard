"""Shared fixtures for the assurance auditors: import path, optional KLayout, synthetic GDS builder."""
import sys
from pathlib import Path

import pytest

ASSURANCE = Path(__file__).resolve().parents[1]
if str(ASSURANCE) not in sys.path:
    sys.path.insert(0, str(ASSURANCE))


@pytest.fixture(scope='session')
def kd():
    """klayout.db, or skip the whole module when KLayout is not importable (no host-wide install; use a venv)."""
    return pytest.importorskip('klayout.db', reason='klayout.db not importable: install klayout in a venv (tools/assurance/README.md)')


@pytest.fixture(scope='session')
def layers(kd):
    import layer_map
    return layer_map.load()


@pytest.fixture
def gds_factory(kd, layers, tmp_path):
    """build(name, top, draw) -> path; draw(cell, box) draws in um with the repo layer map, `box(layer, x0, y0, x1, y1)`."""
    def build(name, top, draw, extra_tops=()):
        ly = kd.Layout()
        ly.dbu = 0.001
        li = {k: ly.layer(*v) for k, v in layers.items()}

        def box(cell, layer, x0, y0, x1, y1):
            x0, x1 = sorted((x0, x1))
            y0, y1 = sorted((y0, y1))
            cell.shapes(li[layer]).insert(kd.Box(int(round(x0 * 1000)), int(round(y0 * 1000)),
                                                 int(round(x1 * 1000)), int(round(y1 * 1000))))
        cell = ly.create_cell(top)
        draw(cell, lambda layer, *c: box(cell, layer, *c))
        for t in extra_tops:
            ly.create_cell(t)
        p = tmp_path / name
        ly.write(str(p))
        return p
    return build
