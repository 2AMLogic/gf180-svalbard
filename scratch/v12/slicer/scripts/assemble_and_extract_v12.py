#!/usr/bin/env python3
"""Assemble V12 pt_slicer (slicer_v12.gds), run Magic DRC, Netgen LVS, and Magic 8.3.678 R+C extraction."""
import sys, os, re, json, shutil, hashlib, subprocess
from pathlib import Path
from collections import defaultdict, deque
import numpy as np
import klayout.db as pya

REPO = Path('/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger')
PROJ = REPO / 'projects/programmable_transceiver_platform'
WRX  = PROJ / 'analog/wired_rx'
TIM  = PROJ / 'analog/timing'
CONV = PROJ / 'analog/converters'
PDK_ROOT = Path('/Users/rwalters/pdks/pdk-root')
MAGIC_BIN = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/tools/magic/bin/magic')
MAGICRC = PDK_ROOT / 'gf180mcuD/libs.tech/magic/gf180mcuD.magicrc'
NETGEN_BIN = Path('/usr/local/bin/netgen')
NETGEN_SETUP = PDK_ROOT / 'gf180mcuD/libs.tech/netgen/gf180mcuD_setup.tcl'

SCR_ROOT = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI')
OUT = SCR_ROOT / 'v12_assembled'
if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir(parents=True)

sys.path.insert(0, str(WRX))
sys.path.append(str(TIM))
sys.path.append(str(CONV))
sys.path.append(str(CONV / 'lib'))
import fastcells as fc
from rcext import fixcap, netstats, joined, base

PITCH = 1.3
L = 0.28
CW = 0.23
TRACK_W = 0.4
TRACK_P = 0.75
RAIL_W = 0.6
PAD_SPAN = 1.2

def s(v):
    return round(round(v / 0.005) * 0.005, 4)

def run_magic(workdir, tcl_name):
    env = {**os.environ, 'PDK_ROOT': str(PDK_ROOT), 'PDK': 'gf180mcuD', 'OMP_NUM_THREADS': '1'}
    cmd = f'ulimit -n 1024; "{MAGIC_BIN}" -dnull -noconsole -rcfile "{MAGICRC}" "{tcl_name}" > "{tcl_name}.log" 2>&1'
    r = subprocess.run(['/bin/bash', '-c', cmd], cwd=workdir, env=env)
    if r.returncode != 0:
        raise RuntimeError(f'Magic failed on {tcl_name}:\n' + (Path(workdir) / f'{tcl_name}.log').read_text()[-2000:])

class RowV12:
    def __init__(self, name, cols, rail_n='VSS', rail_p='VDD', tap_n='VSS', tap_p='VDD', ports=(), wn=2.0, wp=4.0,
                 fixed_tracks=False, left_ports=(), gate_pc_dy=None, symmetric_left_ext=(), v11_pin_x=None):
        self.name, self.cols, self.ports = name, cols, list(ports)
        self.rail_n, self.rail_p, self.tap_n, self.tap_p = rail_n, rail_p, tap_n, tap_p
        self.wn, self.wp = wn, wp
        self.fixed_tracks = fixed_tracks
        self.left_ports = tuple(left_ports)
        self.gate_pc_dy = gate_pc_dy or {}
        self.symmetric_left_ext = set(symmetric_left_ext)
        self.v11_pin_x = v11_pin_x or {}
        self.cmds = []

    def rect(self, layer, x1, y1, x2, y2):
        x1, x2 = sorted((s(x1), s(x2)))
        y1, y2 = sorted((s(y1), s(y2)))
        self.cmds += [f'box values {x1} {y1} {x2} {y2}', f'paint {layer}']

    def label(self, net, layer, x, y, port_index=None):
        self.cmds += [f'box values {s(x - 0.1)} {s(y - 0.1)} {s(x + 0.1)} {s(y + 0.1)}',
                      f'label {net} FreeSans 0.2 0 0 0 c {layer}']
        if port_index is not None:
            self.cmds.append(f'port make {port_index}')

    def via1(self, x, y):
        self.rect('metal1', x - 0.19, y - 0.19, x + 0.19, y + 0.19)
        self.rect('via1', x - 0.13, y - 0.13, x + 0.13, y + 0.13)
        self.rect('metal2', x - 0.2, y - 0.2, x + 0.2, y + 0.2)

    def build(self):
        cols = self.cols
        x0 = [0.6 + i * PITCH / 2 for i in range(len(cols))] if self.fixed_tracks else None
        self._build(x0)
        spots = set(self.spots)
        if self.fixed_tracks:
            x = [0.6 + (0.9 * len(self.left_ports) + 0.9 if self.left_ports else 0.0)]
        else:
            x = [0.6]
        for i in range(1, len(cols)):
            a, b = cols[i - 1]['k'], cols[i]['k']
            if a == 'g' and b == 'g':
                dx = 0.52
            elif a == 'c' and b == 'c':
                dx = 0.65
            elif (i in spots and b == 'c') or (i - 1 in spots and a == 'c'):
                dx = 0.65
            else:
                dx = 0.44
            x.append(x[-1] + dx)
        self.cmds = []
        return self._build(x)

    def _build(self, xpos):
        cols = self.cols
        x = xpos or [0.6 + i * PITCH / 2 for i in range(len(cols))]
        self.spots = []
        wn, wp = [], []
        for i, c in enumerate(cols):
            if c['k'] == 'g':
                wn.append(c.get('wn', self.wn) if c.get('n', True) else 0)
                wp.append(c.get('wp', self.wp) if c.get('p', True) else 0)
            else:
                nb = [cols[j] for j in (i - 1, i + 1) if 0 <= j < len(cols) and cols[j]['k'] == 'g']
                wn.append(max([b.get('wn', self.wn) for b in nb if b.get('n', True)] or [self.wn]))
                wp.append(max([b.get('wp', self.wp) for b in nb if b.get('p', True)] or [self.wp]))
        sep_rail_n = self.rail_n != self.tap_n
        sep_rail_p = self.rail_p != self.tap_p
        y_tapn = 0.3
        y_railn = 1.3 if sep_rail_n else y_tapn
        yn0 = y_railn + RAIL_W / 2 + (1.0 if sep_rail_n else 0.55)
        wn_max = max(wn)
        yn1 = yn0 + wn_max
        nets = []
        def add(n):
            if n and n not in ('-',) and n not in (self.rail_n, self.rail_p, self.tap_n, self.tap_p) and n not in nets:
                nets.append(n)
        for c in cols:
            if c['k'] == 'c':
                add(c.get('n')); add(c.get('p'))
            else:
                for k in ('net', 'netn', 'netp'):
                    if c.get(k): add(c[k])
        for p in self.ports:
            add(p)
        fixed = getattr(self, '_track_index', None) if (xpos is not None and (self.fixed_tracks or hasattr(self, '_track_index'))) else None
        span = {}
        for i, c in enumerate(cols):
            if c['k'] == 'c':
                refs = [c.get('n'), c.get('p')]
            else:
                refs = [c.get('net') if (c.get('n', True) or c.get('p', True)) else None, c.get('netn'), c.get('netp')]
            for n in refs:
                if n in nets:
                    lo, hi = span.get(n, (x[i], x[i]))
                    span[n] = (min(lo, x[i]), max(hi, x[i]))
        xr = x[-1] + 0.6
        for n in nets:
            lo, hi = span.get(n, (xr, xr))
            if n in self.ports:
                hi = xr + 0.6 + 0.9 * self.ports.index(n)
            span[n] = (lo - PAD_SPAN, hi + PAD_SPAN)
        order = sorted(nets, key=lambda n: span[n][0])
        occ = []
        track = {}
        if fixed:
            order = []
            for n in nets:
                track[n] = s(yn1 + 0.75 + fixed[n] * TRACK_P)
            occ = [None] * (max(fixed.values()) + 1)
        for n in order:
            lo, hi = span[n]
            for k, lst in enumerate(occ):
                if all(hi < a or lo > b for a, b in lst):
                    lst.append((lo, hi))
                    break
            else:
                occ.append([(lo, hi)])
                k = len(occ) - 1
            track[n] = s(yn1 + 0.75 + k * TRACK_P)
            self._kidx = getattr(self, '_kidx', {})
            self._kidx[n] = k
        if not xpos and not self.fixed_tracks:
            self._track_index = dict(self._kidx)
        y = yn1 + 0.75 + len(occ) * TRACK_P
        gap_top = y - TRACK_P + 0.55
        ynw = gap_top + 0.15
        yp0 = max(ynw + 0.45, yn1 + 0.45 + 0.45)
        wp_max = max(wp)
        yp1 = yp0 + wp_max
        y_railp = yp1 + (1.0 if sep_rail_p else 0.55) + RAIL_W / 2
        y_tapp = y_railp + 1.0 if sep_rail_p else y_railp
        width = x[-1] + 0.6
        top = y_tapp + 0.3

        # Segmented substrate and N-well tap contacts (no redundant M1||M2 10-mOhm closed ladder loops!)
        self.rect('metal1', 0, y_tapn - RAIL_W / 2, width, y_tapn + RAIL_W / 2)
        self.rect('psubdiff', 0.45, y_tapn - 0.25, width - 0.45, y_tapn + 0.25)
        cx_cut = 0.55
        while cx_cut + 5.80 <= width - 0.55:
            self.rect('psubdiffcont', cx_cut, y_tapn - 0.115, cx_cut + 5.80, y_tapn + 0.115)
            cx_cut = s(cx_cut + 6.50)
        if cx_cut + 0.23 <= width - 0.55:
            self.rect('psubdiffcont', cx_cut, y_tapn - 0.115, width - 0.55, y_tapn + 0.115)

        if sep_rail_n:
            self.rect('metal1', 0, y_railn - RAIL_W / 2, width, y_railn + RAIL_W / 2)
        self.rect('nwell', -0.3, ynw, width + 0.3, top + 0.6)
        self.rect('metal1', 0, y_tapp - RAIL_W / 2, width, y_tapp + RAIL_W / 2)
        self.rect('nsubdiff', 0.45, y_tapp - 0.25, width - 0.45, y_tapp + 0.25)
        cx_cut = 0.55
        while cx_cut + 5.80 <= width - 0.55:
            self.rect('nsubdiffcont', cx_cut, y_tapp - 0.115, cx_cut + 5.80, y_tapp + 0.115)
            cx_cut = s(cx_cut + 6.50)
        if cx_cut + 0.23 <= width - 0.55:
            self.rect('nsubdiffcont', cx_cut, y_tapp - 0.115, width - 0.55, y_tapp + 0.115)
        if sep_rail_p:
            self.rect('metal1', 0, y_railp - RAIL_W / 2, width, y_railp + RAIL_W / 2)

        def islands(side):
            res, cur = [], []
            for i, c in enumerate(cols):
                present = (c.get(side, True) not in ('-', False)) if c['k'] == 'c' else bool(c.get(side, True))
                if present: cur.append(i)
                else:
                    if cur: res.append(cur)
                    cur = []
            if cur: res.append(cur)
            return res

        for side, layer, y0, ws in (('n', 'ndiff', yn0, wn), ('p', 'pdiff', yp0, wp)):
            for isl in islands(side):
                for i in isl:
                    if cols[i]['k'] == 'g' and i in (isl[0], isl[-1]):
                        raise ValueError(f'{self.name}: diffusion island must end on a contact column')
                    core = CW / 2 + 0.07
                    xl = x[i] - (core if i == isl[0] else (x[i] - x[i - 1]) / 2)
                    xr_i = x[i] + (core if i == isl[-1] else (x[i + 1] - x[i]) / 2)
                    if cols[i]['k'] == 'c':
                        self.rect(layer, x[i] - core, y0, x[i] + core, y0 + ws[i])
                        if i != isl[0]:
                            self.rect(layer, xl, y0, x[i] - core, y0 + min(ws[i], ws[i - 1]))
                        if i != isl[-1]:
                            self.rect(layer, x[i] + core, y0, xr_i, y0 + min(ws[i], ws[i + 1]))
                        continue
                    self.rect(layer, xl, y0, xr_i, y0 + ws[i])

        used = {}
        vias = {}
        v1_tapn_xs = []
        v1_tapp_xs = []
        for i, c in enumerate(cols):
            if c['k'] != 'c': continue
            for side, ctype, y0, ws, rail_y, rail in (('n', 'ndiffc', yn0, wn, y_railn, self.rail_n),
                                                      ('p', 'pdiffc', yp0, wp, y_railp, self.rail_p)):
                net = c.get(side)
                if net in (None, '-'): continue
                w = ws[i]
                self.rect(ctype, x[i] - CW / 2, y0 + 0.065, x[i] + CW / 2, y0 + w - 0.065)
                self.rect('metal1', x[i] - CW / 2, y0 + 0.0, x[i] + CW / 2, y0 + w)
                tap_net = self.tap_n if side == 'n' else self.tap_p
                sep = sep_rail_n if side == 'n' else sep_rail_p
                if net == rail:
                    self.rect('metal1', x[i] - CW / 2, min(rail_y, y0 + 0.07), x[i] + CW / 2, max(rail_y, y0 + w - 0.07))
                elif net == tap_net:
                    ty0 = y_tapn if side == 'n' else y_tapp
                    if not sep:
                        self.rect('metal1', x[i] - CW / 2, min(ty0, y0 + 0.07), x[i] + CW / 2, max(ty0, y0 + w - 0.07))
                    else:
                        yj = (rail_y + RAIL_W / 2 + 0.45) if side == 'n' else (rail_y - RAIL_W / 2 - 0.45)
                        yc = y0 + 0.07 if side == 'n' else y0 + w - 0.07
                        self.rect('metal1', x[i] - CW / 2, min(yj, yc), x[i] + CW / 2, max(yj, yc))
                        self.via1(x[i], yj)
                        self.rect('metal2', x[i] - 0.2, min(yj, ty0), x[i] + 0.2, max(yj, ty0))
                        self.via1(x[i], ty0)
                        if side == 'n': v1_tapn_xs.append(x[i])
                        else: v1_tapp_xs.append(x[i])
                else:
                    ty = track[net]
                    if side == 'n':
                        self.rect('metal1', x[i] - CW / 2, y0 + 0.07, x[i] + CW / 2, ty)
                        used.setdefault(i, []).append((y0, ty + 0.2))
                    else:
                        self.rect('metal1', x[i] - CW / 2, ty, x[i] + CW / 2, y0 + w - 0.07)
                        used.setdefault(i, []).append((ty - 0.2, y0 + w))
                    self.via1(x[i], ty)
                    vias.setdefault(net, []).append(x[i])

        for i, c in enumerate(cols):
            if c['k'] != 'g': continue
            segs = []
            nn = c.get('netn', c.get('net') if c.get('n', True) else None)
            pn = c.get('netp', c.get('net') if c.get('p', True) else None)
            if pn == self.tap_p and not nn:
                yj = s(yp0 + wp[i] + 1.05)
                outer_j = i - 1 if (i > 0 and cols[i-1]['k'] == 'c' and wp[i-1] <= wp[i]) else i + 1
                self.spots.append(outer_j)
                xc = x[outer_j]
                self.rect('polysilicon', x[i] - L / 2, yp0 - 0.22, x[i] + L / 2, yj + 0.18)
                self.rect('polysilicon', min(x[i], xc) - 0.18, yj - 0.18, max(x[i], xc) + 0.18, yj + 0.18)
                self.rect('polycontact', xc - 0.115, yj - 0.115, xc + 0.115, yj + 0.115)
                self.via1(xc, yj)
                self.rect('metal2', xc - 0.2, yj, xc + 0.2, y_tapp)
                self.via1(xc, y_tapp)
                v1_tapp_xs.append(xc)
                continue
            if nn and pn and nn == pn:
                segs.append((nn, yn0 - 0.22, yp0 + wp[i] + 0.22))
            else:
                if nn: segs.append((nn, yn0 - 0.22, track[nn] + 0.2))
                if pn:
                    ty_p = track[pn] + self.gate_pc_dy.get(pn, 0.0)
                    segs.append((pn, min(track[pn], ty_p) - 0.2, yp0 + wp[i] + 0.22))
                if nn and pn and not track[nn] + 0.65 < track[pn]:
                    raise ValueError(f'{self.name}: split gate column {i}: N net {nn} must sit below P net {pn}')
            for net, yb, yt in segs:
                ty = track[net]
                dy_pc = self.gate_pc_dy.get(net, 0.0)
                ty_pc = s(ty + dy_pc)
                self.rect('polysilicon', x[i] - L / 2, min(yb, ty_pc - 0.2), x[i] + L / 2, yt)
                spot = None
                reuse = False
                for j in (i - 1, i + 1):
                    if 0 <= j < len(cols) and cols[j]['k'] == 'c' and (net, ty_pc) in used.get(('pcn', j), []):
                        spot, reuse = j, True
                        break
                if spot is None:
                    for j in (i + 1, i - 1):
                        if 0 <= j < len(cols) and cols[j]['k'] == 'c':
                            ylo_m1, yhi_m1 = min(ty, ty_pc), max(ty, ty_pc)
                            if all(yhi_m1 + 0.45 < a or ylo_m1 - 0.45 > b for a, b in used.get(j, [])) and \
                                    all(abs(ty_pc - yy) > 0.6 and abs(ty - yy) > 0.6 for yy in used.get(('pc', j), [])):
                                spot = j
                                break
                if spot is None:
                    raise ValueError(f'{self.name}: no free poly-contact spot for gate column {i} ({net})')
                xc = x[spot]
                self.spots.append(spot)
                self.rect('polysilicon', min(x[i], xc) - 0.18, ty_pc - 0.18, max(x[i], xc) + 0.18, ty_pc + 0.18)
                if reuse:
                    continue
                used.setdefault(('pc', spot), []).append(ty_pc)
                if dy_pc:
                    used.setdefault(('pc', spot), []).append(ty)
                used.setdefault(('pcn', spot), []).append((net, ty_pc))
                self.rect('polycontact', xc - 0.115, ty_pc - 0.115, xc + 0.115, ty_pc + 0.115)
                self.rect('metal1', xc - 0.19, min(ty, ty_pc) - 0.19, xc + 0.19, max(ty, ty_pc) + 0.19)
                self.rect('via1', xc - 0.13, ty - 0.13, xc + 0.13, ty + 0.13)
                self.rect('metal2', xc - 0.2, ty - 0.2, xc + 0.2, ty + 0.2)
                vias.setdefault(net, []).append(xc)

        pins = {}
        max_pin_hi = width
        for k, n in enumerate(nets):
            xs = vias.get(n, [])
            lo, hi = (min(xs), max(xs)) if xs else (width, width)
            if n in self.symmetric_left_ext:
                lo = min(lo, 1.5)
            if n in self.left_ports:
                lo = 0.6 + 0.9 * self.left_ports.index(n)
                hi = max(xs) if xs else lo
                pins[n] = (s(lo), track[n])
            elif n in self.ports:
                if n in self.v11_pin_x:
                    hi = max(hi, width + 0.6, self.v11_pin_x[n])
                else:
                    hi = width + 0.6 + 0.9 * self.ports.index(n)
                pins[n] = (s(hi), track[n])
                max_pin_hi = max(max_pin_hi, hi)
            if hi > lo:
                self.rect('metal2', lo - 0.2, track[n] - TRACK_W / 2, hi + 0.2, track[n] + TRACK_W / 2)
            if xs:
                self.track_starts = getattr(self, 'track_starts', {})
                self.track_starts[n] = (lo, track[n])
        self.active_width = s(width)
        self.width = s(max(width, max_pin_hi + 0.2))
        self.top = s(top)
        self.pins = pins
        self.rails = dict(tap_n=(self.tap_n, s(y_tapn)), rail_n=(self.rail_n, s(y_railn)),
                          rail_p=(self.rail_p, s(y_railp)), tap_p=(self.tap_p, s(y_tapp)))
        return self

    def emit(self, work, port_order):
        idx = {p: i + 1 for i, p in enumerate(port_order)}
        for n, (px, py) in self.pins.items():
            self.label(n, 'metal2', px, py, idx[n])
        for n, (lo, ty) in getattr(self, 'track_starts', {}).items():
            if n not in self.pins:
                self.label(n, 'metal2', lo, ty)
        done = set()
        for key, (net, yy) in self.rails.items():
            if net in done: continue
            done.add(net)
            self.label(net, 'metal1', 0.3, yy, idx.get(net))
        script = ['crashbackups stop', f'load {self.name}', 'units microns', 'snap internal'] + self.cmds + ['save', 'quit -noprompt']
        Path(work).mkdir(parents=True, exist_ok=True)
        (Path(work) / 'layout.tcl').write_text('\n'.join(script) + '\n')

# Load V11 pin X positions so ECO cells meet existing M2 escape wires with 0 overshoot
FAST = WRX / 'generated/fast'
V11_PINS = {cn: {k: v[0] for k, v in json.loads((FAST / f'{cn}.pins.json').read_text())['pins'].items()}
            for cn in ('ws_sa', 'ws_sae', 'ws_ctl', 'ws_aux')}

C, BRK, fet = fc.C, fc.BRK, fc.fet
WP_IN, WP_LAT, WN_LAT, WN_RST, WP_TAIL, WP_HDR, NHDR = 8, 8, 4, 2, 5, 8, 6
WF_BASE, WF_DELTA = 0.5, (-0.065, 0.155, 0.26)
WF3_BASE, WF3_DELTA, WF3_DELTA_D = 0.6, -0.075, -0.055
NDEC = 8
WA_AUX = 6.0
WTP = (0.665, 1.33, 2.665)
WTN = (0.635, 1.275, 2.55)

def c(n, p): return dict(k='c', n=n, p=p)
def g(netn, netp, wn=2, wp=4):
    d = dict(k='g', n=netn is not None, p=netp is not None, wn=wn, wp=wp)
    if netn and netp and netn == netp: d['net'] = netn
    else:
        d['net'] = netn or netp
        if netn: d['netn'] = netn
        if netp: d['netp'] = netp
    return d

def sa_v12(aux=False):
    d3 = WF3_DELTA if aux else WF3_DELTA_D
    cname = 'ws_sae' if aux else 'ws_sa'
    cols = [
        c('f3a', '-'), g('TF3', None, WF3_BASE), c('1pa', '-'), BRK,
        c('f0a', '-'), g('TF0', None, WF_BASE), c('1pa', '-'), g('TF1', None, WF_BASE), c('f1a', '-'), BRK,
        c('f2a', '-'), g('TF2', None, WF_BASE), c('1pa', '-'), g('TP2', None, WTP[2]), c('t2p', '-'), BRK,
        c('VSS', '-'), g('2oa', None, 0.5), c('VSS', '-'), BRK,
        c('TP0', '-'), BRK, c('TN0', '-'), BRK, c('TF0', '-'), BRK, c('TF1', '-'), BRK, c('TF2', '-'), BRK, c('TF3', '-'), BRK,
        c('VSS', '1pa'), g('3ob', '3ob', 4, WP_LAT), c('2oa', '2oa'),
        g('3ob', '3ob', 4, WP_LAT), c('VSS', '1pa'),
        g('CK', 'INP', WN_RST, WP_IN), c('1pa', 'x'), g('TP0', 'INP', WTP[0], WP_IN), c('t0p', '1pa'),
        g(None, 'INP', 2, WP_IN), c('t1p', 'x'), g('TP1', 'CK', WTP[1], WP_TAIL), c('1pa', 'VSA'),
        g(None, 'CK', 2, WP_TAIL), c('VSS', 'x'), g('CK', 'CK', 2, WP_TAIL), c('2oa', 'VSA'),
        g('CK', 'CK', 2, WP_TAIL), c('VSS', 'x'), g('CK', 'CK', 2, WP_TAIL), c('3ob', 'VSA'),
        g('CK', 'CK', 2, WP_TAIL), c('VSS', 'x'), g(None, 'CK', 2, WP_TAIL), c('4pb', 'VSA'),
        g('TN1', 'CK', WTN[1], WP_TAIL), c('t1n', 'x'), g(None, 'INN', 2, WP_IN), c('t0n', '4pb'),
        g('TN0', 'INN', WTN[0], WP_IN), c('4pb', 'x'), g('CK', 'INN', WN_RST, WP_IN), c('VSS', '4pb'),
        g('2oa', '2oa', 4, WP_LAT), c('3ob', '3ob'), g('2oa', '2oa', 4, WP_LAT), c('VSS', '4pb'),
        BRK, c('t2n', '-'), g('TN2', None, WTN[2]), c('4pb', '-'), g('TF2', None, round(WF_BASE + WF_DELTA[2], 3)), c('f2b', '-'),
        BRK, c('f1b', '-'), g('TF1', None, round(WF_BASE + WF_DELTA[1], 3)), c('4pb', '-'), g('TF0', None, round(WF_BASE + WF_DELTA[0], 3)),
        c('f0b', '-'),
        BRK, c('4pb', '-'), g('TF3', None, round(WF3_BASE + d3, 3)), c('f3b', '-'),
        BRK,
        c('-', 'VDD')] + sum(([g(None, 'ENB', 2, WP_HDR), c('-', 'VSA' if k % 2 == 0 else 'VDD')] for k in range(NHDR)), [])

    net = []
    net += [fet('pl1', '2oa', '3ob', '1pa', 'VDD', 8, 'p'), fet('pl2', '2oa', '3ob', '1pa', 'VDD', 8, 'p'),
            fet('pi1', '1pa', 'INP', 'x', 'VDD', 8, 'p'), fet('pi2', '1pa', 'INP', 'x', 'VDD', 8, 'p'),
            fet('pi3', '1pa', 'INP', 'x', 'VDD', 8, 'p'),
            fet('pi4', '4pb', 'INN', 'x', 'VDD', 8, 'p'), fet('pi5', '4pb', 'INN', 'x', 'VDD', 8, 'p'),
            fet('pi6', '4pb', 'INN', 'x', 'VDD', 8, 'p'),
            fet('pr1', '3ob', '2oa', '4pb', 'VDD', 8, 'p'), fet('pr2', '3ob', '2oa', '4pb', 'VDD', 8, 'p')]
    net += [fet(f'pt{k}', 'x', 'CK', 'VSA', 'VDD', WP_TAIL, 'p') for k in range(8)]
    net += [fet(f'ph{k}', 'VSA', 'ENB', 'VDD', 'VDD', WP_HDR, 'p') for k in range(NHDR)]
    net += [fet('nl1', '2oa', '3ob', 'VSS', 'VSS', 4), fet('nl2', '2oa', '3ob', 'VSS', 'VSS', 4),
            fet('nl3', '3ob', '2oa', 'VSS', 'VSS', 4), fet('nl4', '3ob', '2oa', 'VSS', 'VSS', 4),
            fet('nr1', '1pa', 'CK', 'VSS', 'VSS', WN_RST), fet('nr2', '4pb', 'CK', 'VSS', 'VSS', WN_RST),
            fet('nr3', '2oa', 'CK', 'VSS', 'VSS', 2), fet('nr4', '2oa', 'CK', 'VSS', 'VSS', 2),
            fet('nr5', '3ob', 'CK', 'VSS', 'VSS', 2), fet('nr6', '3ob', 'CK', 'VSS', 'VSS', 2),
            fet('tp0', 't0p', 'TP0', '1pa', 'VSS', WTP[0]), fet('tp1', 't1p', 'TP1', '1pa', 'VSS', WTP[1]),
            fet('tn0', 't0n', 'TN0', '4pb', 'VSS', WTN[0]), fet('tn1', 't1n', 'TN1', '4pb', 'VSS', WTN[1]),
            fet('tp2', 't2p', 'TP2', '1pa', 'VSS', WTP[2]), fet('tn2', '4pb', 'TN2', 't2n', 'VSS', WTN[2]),
            fet('cb2oa', 'VSS', '2oa', 'VSS', 'VSS', 0.5),
            fet('cb3ob', 'VSS', '3ob', 'VSS', 'VSS', 0.5),
            fet('tfa3', 'f3a', 'TF3', '1pa', 'VSS', WF3_BASE), fet('tfb3', '4pb', 'TF3', 'f3b', 'VSS', round(WF3_BASE + d3, 3))]
    for k in range(3):
        net += [fet(f'tfa{k}', f'f{k}a', f'TF{k}', '1pa', 'VSS', WF_BASE),
                fet(f'tfb{k}', f'f{k}b', f'TF{k}', '4pb', 'VSS', round(WF_BASE + WF_DELTA[k], 3))]

    S = C('VSS', 'VDD', same=False)
    def nor2(a, b, y, pre, wn=2, wp=8, xa=False):
        cc = [S, g(a, a, wn, wp), dict(k='c', n=y, p=None), g(b, b, wn, wp), C('VSS', y, same=False)]
        nn = [fet(pre + 'n1', y, a, 'VSS', 'VSS', wn), fet(pre + 'n2', y, b, 'VSS', 'VSS', wn),
              fet(pre + 'p1', pre + 'm', a, 'VDD', 'VDD', wp, 'p'), fet(pre + 'p2', y, b, pre + 'm', 'VDD', wp, 'p')]
        if xa:
            cc += [g(a, None, wn), c(y, '-')]
            nn.append(fet(pre + 'n3', y, a, 'VSS', 'VSS', wn))
        return cc, nn
    def inv(a, y, pre, wn, wp):
        return [S, g(a, a, wn, wp), C(y)], [fet(pre + 'n', y, a, 'VSS', 'VSS', wn), fet(pre + 'p', y, a, 'VDD', 'VDD', wp, 'p')]
    def inv3(a, y, pre, wn, wp):
        return ([S, g(a, a, wn, wp), C(y), g(a, a, wn, wp), S, g(a, a, wn, wp), C(y)],
                [fet(pre + f'n{k}', y, a, 'VSS', 'VSS', wn) for k in range(3)] +
                [fet(pre + f'p{k}', y, a, 'VDD', 'VDD', wp, 'p') for k in range(3)])

    cb3_cols = [c('VSS', '-'), g('3ob', None, 0.5), c('VSS', '-')]
    for cc, nn in ((cb3_cols, []),
                   nor2('2oa', 'lqb', 'lq', 'la', 4, 4, True),
                   nor2('3ob', 'lq', 'lqb', 'lb', 4, 4, True),
                   nor2('lqb', 'ENB', 'o1', 'lo', 2, 4),
                   nor2('lq', 'ENB', 'o1d', 'ld', 2, 4),
                   inv('o1', 'o2', 'b1', 4, 8),
                   inv3('o2', 'Q', 'b2', 4, 8)):
        cols += [BRK] + cc
        net += nn

    kk = next(i for i in range(len(cols) - 1) if cols[i].get('n') == 'VSS' and cols[i].get('p') == '4pb'
              and cols[i + 1] is BRK and cols[i + 2].get('n') == 't2n')
    gn_a = 'AXN' if aux else 'VDD'
    gn_b = 'AXP' if aux else 'VDD'
    cols[kk + 1:kk + 1] = [g(None, gn_b, 2, WA_AUX), c('-', 'x')]
    k0 = next(i for i in range(len(cols)) if cols[i].get('n') == 'VSS' and cols[i].get('p') == '1pa'
              and cols[i - 1] is BRK)
    cols[k0:k0] = [c('-', 'x'), g(None, gn_a, 2, WA_AUX)]
    net += [fet('pxa', '1pa', gn_a, 'x', 'VDD', WA_AUX, 'p'), fet('pxb', '4pb', gn_b, 'x', 'VDD', WA_AUX, 'p')]

    ports = ['TP0', 'TP1', 'TP2', 'TF0', 'INP', 'INN', 'TF1', 'TN0', 'TN1'] + (['AXN', 'AXP'] if aux else []) + \
            ['TN2', 'TF2', 'TF3', 'Q', 'ENB', 'CK']
    row = RowV12(cname, cols, rail_p='VSA', tap_p='VDD', ports=ports, wn=2, wp=8,
                 fixed_tracks=True,
                 left_ports=('INP', 'INN') if aux else (),
                 gate_pc_dy={'INP': 0.875},
                 symmetric_left_ext=('INP', 'INN') if not aux else (),
                 v11_pin_x=V11_PINS[cname])
    order = ['t0p', 't1p', 't0n', 't1n', '2oa', '3ob', 'lq', 'lqb', 'o1', 'o2', 'TP1', 'TN0', 'TN1', 'CK', 'TP0',
             'INP', 'INN', 'ENB', 'Q', '1pa', '4pb', 'x', 't2p', 't2n', 'TP2', 'TN2', 'o1d',
             'f0a', 'f1a', 'f2a', 'f0b', 'f1b', 'f2b', 'TF0', 'TF1', 'TF2', 'f3a', 'f3b', 'TF3']
    if aux:
        k = order.index('1pa')
        order = order[:k] + ['AXN', 'AXP'] + order[k:]
    row._track_index = {n: k for k, n in enumerate(order)}
    return row, ports + ['VDD', 'VSS'], net

def ctl_v12():
    S = C('VSS', 'VDD', same=False)
    cols = [S, g('EN', 'EN', 4, 8), C('ENB'), BRK,
            S, g('CKP0', 'CKP0', 4, 4), dict(k='c', n=None, p='qb'), g('EN', 'EN', 4, 4), C('qb', 'VDD', same=False), BRK,
            S, g('qb', 'qb', 4, 8), C('QCK')]
    net = [fet('en', 'ENB', 'EN', 'VSS', 'VSS', 4), fet('ep', 'ENB', 'EN', 'VDD', 'VDD', 8, 'p'),
           fet('qn1', 'qm', 'CKP0', 'VSS', 'VSS', 4), fet('qn2', 'qb', 'EN', 'qm', 'VSS', 4),
           fet('qp1', 'qb', 'CKP0', 'VDD', 'VDD', 4, 'p'), fet('qp2', 'qb', 'EN', 'VDD', 'VDD', 4, 'p'),
           fet('on', 'QCK', 'qb', 'VSS', 'VSS', 4), fet('op', 'QCK', 'qb', 'VDD', 'VDD', 8, 'p')]
    ports = ['EN', 'CKP0', 'ENB', 'QCK']
    return RowV12('ws_ctl', cols, ports=ports, wn=2, wp=4, fixed_tracks=False, v11_pin_x=V11_PINS['ws_ctl']), ports + ['VDD', 'VSS'], net

def aux_v12():
    S = C('VSS', 'VDD', same=False)
    def inv(a, y, pre, wn, wp):
        return [S, g(a, a, wn, wp), C(y)], [fet(pre + 'n', y, a, 'VSS', 'VSS', wn), fet(pre + 'p', y, a, 'VDD', 'VDD', wp, 'p')]
    def nor2(a, b, y, pre, wn=2, wp=8):
        return ([S, g(a, a, wn, wp), dict(k='c', n=y, p=None), g(b, b, wn, wp), C('VSS', y, same=False)],
                [fet(pre + 'n1', y, a, 'VSS', 'VSS', wn), fet(pre + 'n2', y, b, 'VSS', 'VSS', wn),
                 fet(pre + 'p1', pre + 'm', a, 'VDD', 'VDD', wp, 'p'), fet(pre + 'p2', y, b, pre + 'm', 'VDD', wp, 'p')])
    cols, net = [], []
    for cc, nn in (inv('SA0', 's0b', 'xi0', 1, 2), nor2('s0b', 'SA1', 'ena', 'xe', 1, 2),
                   inv('ena', 'enab', 'xi1', 1, 2), inv('SA1', 's1b', 'xi2', 1, 2), inv('s1b', 's1n', 'xi3', 1, 2)):
        cols += ([BRK] if cols else []) + cc
        net += nn
    cols += [BRK, c('VTAN', '-'), g('ena', None, 2), c('AXN', '-'), g('s1n', None, 2), c('VTBN', '-'),
             BRK, c('VTAP', '-'), g('ena', None, 2), c('AXP', '-'), g('s1n', None, 2), c('VTBP', '-'),
             BRK, c('-', 'VTAN'), g(None, 'enab', 1, 4), c('-', 'AXN'), g(None, 's1b', 1, 4), c('-', 'VTBN'),
             BRK, c('-', 'VTAP'), g(None, 'enab', 1, 4), c('-', 'AXP'), g(None, 's1b', 1, 4), c('-', 'VTBP'),
             BRK, c('-', 'AXN'), g(None, 'SA1', 2, 2), c('-', 'pu1'), g(None, 'SA0', 2, 2), c('-', 'VDD'),
             g(None, 'SA0', 2, 2), c('-', 'pu2'), g(None, 'SA1', 2, 2), c('-', 'AXP')]
    for ln in ('AXN', 'AXP'):
        cols += [BRK, c('-', 'VDD')]
        for k in range(NDEC):
            cols += [g(None, ln, 2, 4), c('-', 'VDD')]
            net.append(fet(f'dc{ln[-1].lower()}{k}', 'VDD', ln, 'VDD', 'VDD', 4, 'p'))
    for tg_, a_, b_ in (('ta', 'VTAN', 'AXN'), ('tb', 'VTAP', 'AXP')):
        net += [fet(tg_ + 'n', a_, 'ena', b_, 'VSS', 2), fet(tg_ + 'p', a_, 'enab', b_, 'VDD', 4, 'p')]
    for tg_, a_, b_ in (('tc', 'AXN', 'VTBN'), ('td', 'AXP', 'VTBP')):
        net += [fet(tg_ + 'n', a_, 's1n', b_, 'VSS', 2), fet(tg_ + 'p', a_, 's1b', b_, 'VDD', 4, 'p')]
    net += [fet('pu1b', 'AXN', 'SA1', 'pu1', 'VDD', 2, 'p'), fet('pu1a', 'pu1', 'SA0', 'VDD', 'VDD', 2, 'p'),
            fet('pu2a', 'VDD', 'SA0', 'pu2', 'VDD', 2, 'p'), fet('pu2b', 'pu2', 'SA1', 'AXP', 'VDD', 2, 'p')]
    ports = ['SA0', 'SA1', 'VTAP', 'VTAN', 'VTBP', 'VTBN', 'AXN', 'AXP']
    row = RowV12('ws_aux', cols, ports=ports, wn=1, wp=2, fixed_tracks=True, v11_pin_x=V11_PINS['ws_aux'])
    order = ['SA0', 'SA1', 'enab', 's1b', 's0b', 'VTAN', 'VTBN', 'VTAP', 'VTBP', 'AXN', 'AXP', 'pu1', 'pu2', 'ena', 's1n']
    row._track_index = {n: k for k, n in enumerate(order)}
    return row, ports + ['VDD', 'VSS'], net

CELLS_V12 = dict(ws_sa=lambda: sa_v12(False), ws_sae=lambda: sa_v12(True), ws_ctl=ctl_v12, ws_aux=aux_v12)

print("--- Step 1: Build & DRC/LVS all 4 V12 subcells ---")
cell_info = {}
for cname, fn in CELLS_V12.items():
    row, ports, net = fn()
    row.build()
    cdir = OUT / 'cells' / cname
    row.emit(cdir, ports)
    run_magic(cdir, 'layout.tcl')
    (cdir / 'check.tcl').write_text('\n'.join([
        'crashbackups stop', f'load {cname}', 'select top cell',
        'drc euclidean on', 'drc style drc(full)', 'drc check', 'drc catchup',
        'set f [open drc-count.txt w]', 'puts $f [drc list count total]', 'close $f',
        'extract all', 'ext2spice lvs', f'ext2spice -o {cname}.lvs.spice',
        f'gds write {cname}.gds', 'quit -noprompt'
    ]) + '\n')
    run_magic(cdir, 'check.tcl')
    drc_cnt = (cdir / 'drc-count.txt').read_text().strip()
    sch = f'.subckt {cname} {" ".join(ports)}\n' + '\n'.join(net) + f'\n.ends {cname}\n'
    (cdir / 'schematic.spice').write_text(sch)
    subprocess.run([str(NETGEN_BIN), '-batch', 'lvs', f'{cname}.lvs.spice {cname}', f'schematic.spice {cname}',
                    str(NETGEN_SETUP), 'lvs.txt'], cwd=cdir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lvs_txt = (cdir / 'lvs.txt').read_text()
    ok_lvs = 'Circuits match uniquely' in lvs_txt and 'Property errors were found' not in lvs_txt
    assert drc_cnt == '0' and ok_lvs, f'{cname} failed: DRC={drc_cnt} LVS={ok_lvs}'
    cell_info[cname] = dict(row=row, ports=ports, net=net, gds=cdir / f'{cname}.gds')
    print(f"  [{cname}] active_w={row.active_width} total_w={row.width} top={row.top} DRC=0 LVS=PASS ({len(net)} devs)")

print("\n--- Step 2: Assemble pt_slicer (slicer_v12.gds) via KLayout ---")
ly = pya.Layout()
ly.read(str(WRX / 'generated/slicer.gds'))
dbu = ly.dbu
top = ly.cell('pt_slicer')

def box_um(x1, y1, x2, y2):
    return pya.Box(int(round(x1 / dbu)), int(round(y1 / dbu)), int(round(x2 / dbu)), int(round(y2 / dbu)))

# 2a. Replace subcell geometry inside pt_slicer__ws_{sa,sae,ctl,aux}
for cname in ('ws_sa', 'ws_sae', 'ws_ctl', 'ws_aux'):
    dst = ly.cell(f'pt_slicer__{cname}')
    dst.clear()
    src_ly = pya.Layout()
    src_ly.read(str(cell_info[cname]['gds']))
    src_cell = src_ly.cell(cname)
    for li_src in src_ly.layer_indexes():
        linfo = src_ly.get_info(li_src)
        # Skip subcell text labels on M1/M2 so top-level ports remain the only top ports
        if linfo.datatype != 0:
            continue
        li_dst = ly.layer(linfo.layer, linfo.datatype)
        for sh in src_cell.shapes(li_src).each():
            dst.shapes(li_dst).insert(sh)

# 2b. Remove ONLY redundant top-level 0.38x0.38 M1 + 0.26x0.26 Via1 right-pin landing dots
# (Subcells already bring signal pins out on M2; leaving old M1+Via1 dots inside expanded active_width would short M2 to internal M1!)
sub_placements = [
    ('ws_sa',  3.75,   2.00), ('ws_sae', 114.55,   2.00),
    ('ws_sa',  3.75,  82.57), ('ws_sae', 114.55,  82.57),
    ('ws_sa',  3.75, 163.14), ('ws_sae', 114.55, 163.14),
    ('ws_sa',  3.75, 243.71), ('ws_sae', 114.55, 243.71),
    ('ws_ctl', 3.75, 324.28),
    ('ws_aux', 21.51, 324.28), ('ws_aux', 91.52, 324.28), ('ws_aux', 161.53, 324.28), ('ws_aux', 231.54, 324.28),
]
removed_m1, removed_v1 = 0, 0
for lnum, counter_name in ((34, 'M1'), (35, 'Via1')):
    li = ly.find_layer(lnum, 0)
    to_del = []
    for sh in top.shapes(li).each():
        b = sh.bbox()
        x1, y1, x2, y2 = b.left * dbu, b.bottom * dbu, b.right * dbu, b.top * dbu
        w_sh, h_sh = x2 - x1, y2 - y1
        if w_sh > 0.42 or h_sh > 0.42:
            continue
        cx, cy = 0.5 * (x1 + x2), 0.5 * (y1 + y2)
        for cname, ox, oy in sub_placements:
            h_sub = cell_info[cname]['row'].top
            w_sub = cell_info[cname]['row'].width
            # Keep left-edge VSS/VDD (cx - ox < 2.0) and ws_sae left INP/INN (cx - ox < 3.0); delete right-port M1+Via1 dots!
            if (ox + 4.0) <= cx <= (ox + w_sub + 2.0) and (oy + 1.5) <= cy <= (oy + h_sub - 1.5):
                to_del.append(sh)
                break
    for sh in to_del:
        top.shapes(li).erase(sh)
    if lnum == 34: removed_m1 = len(to_del)
    else: removed_v1 = len(to_del)
print(f"  Removed redundant right-port M1 dots={removed_m1}, Via1 dots={removed_v1}")

# Helper to query obstacle clearance across full pt_slicer hierarchy
def has_hit(lnum, x1, y1, x2, y2, margin=0.45):
    li = ly.find_layer(lnum, 0)
    if li is None:
        return False
    q = box_um(x1 - margin, y1 - margin, x2 + margin, y2 + margin)
    it = top.begin_shapes_rec_overlapping(li, q)
    return not it.at_end()

li_comp  = ly.layer(22, 0)
li_pplus = ly.layer(31, 0)
li_cont  = ly.layer(33, 0)
li_m1    = ly.layer(34, 0)
li_v1    = ly.layer(35, 0)
li_m2    = ly.layer(36, 0)
li_v2    = ly.layer(38, 0)
li_m3    = ly.layer(42, 0)
li_v3    = ly.layer(40, 0)

def add_via2(x, y):
    top.shapes(li_m2).insert(box_um(x - 0.20, y - 0.20, x + 0.20, y + 0.20))
    top.shapes(li_v2).insert(box_um(x - 0.13, y - 0.13, x + 0.13, y + 0.13))
    top.shapes(li_m3).insert(box_um(x - 0.20, y - 0.20, x + 0.20, y + 0.20))

def add_via3(x, y):
    top.shapes(li_m3).insert(box_um(x - 0.20, y - 0.20, x + 0.20, y + 0.20))
    top.shapes(li_v3).insert(box_um(x - 0.13, y - 0.13, x + 0.13, y + 0.13))
    # Note: we do NOT touch M4 (46/0)! Via3 lands strictly inside existing 1.0 um wide M4 VDD_WIRE_SW / VSS rails!

# 2c. Add dual-side & multi-point VDD_WIRE_SW and VSS M3 straps on every subcell instance!
strap_count = {'VDD': 0, 'VSS': 0}
for cname, ox, oy in sub_placements:
    r = cell_info[cname]['row']
    y_tapn = oy + 0.30
    y_tapp = oy + r.rails['tap_p'][1]
    if oy < 300.0:
        y_vdd_m4 = oy + 49.05   # existing 1.0 um M4 VDD_WIRE_SW bar [oy+48.55 .. oy+49.55]
        y_vss_m4 = oy + 50.37   # existing 1.0 um M4 VSS bar [oy+49.87 .. oy+50.87]
        cand_dx = [16.5, 40.5, 64.5, s(r.active_width - 0.45)]
    else:
        y_vdd_m4 = 346.38       # row 4 existing M4 VDD_WIRE_SW bar [345.88 .. 346.88]
        y_vss_m4 = 347.70       # row 4 existing M4 VSS bar [347.20 .. 348.20]
        if cname == 'ws_ctl':
            cand_dx = [s(r.active_width - 0.45)]
        else:
            cand_dx = [27.0, s(r.active_width - 0.45)]

    for dx in cand_dx:
        xv = s(ox + dx)
        xv_vdd = s(xv - 0.50)
        xv_vss = s(xv + 0.50) if xv + 0.50 <= ox + r.active_width - 0.35 else s(xv - 1.40)
        # VDD strap: M1 (y_tapp) -> Via1 -> M2 -> Via2 -> M3 -> Via3 -> M4 (y_vdd_m4)
        if (ox + 1.0 <= xv_vdd <= ox + r.active_width - 0.35
                and not has_hit(35, xv_vdd - 0.13, y_tapp - 0.13, xv_vdd + 0.13, y_tapp + 0.13, margin=0.35)
                and not has_hit(36, xv_vdd - 0.20, y_tapp - 0.20, xv_vdd + 0.20, y_tapp + 0.20, margin=0.35)
                and not has_hit(42, xv_vdd - 0.20, y_tapp - 0.20, xv_vdd + 0.20, y_vdd_m4 + 0.20, margin=0.45)
                and not has_hit(40, xv_vdd - 0.13, y_vdd_m4 - 0.13, xv_vdd + 0.13, y_vdd_m4 + 0.13, margin=0.45)
                and not has_hit(38, xv_vdd - 0.13, y_tapp - 0.13, xv_vdd + 0.13, y_tapp + 0.13, margin=0.45)):
            top.shapes(li_m1).insert(box_um(xv_vdd - 0.20, y_tapp - 0.20, xv_vdd + 0.20, y_tapp + 0.20))
            top.shapes(li_v1).insert(box_um(xv_vdd - 0.13, y_tapp - 0.13, xv_vdd + 0.13, y_tapp + 0.13))
            add_via2(xv_vdd, y_tapp)
            top.shapes(li_m3).insert(box_um(xv_vdd - 0.20, y_tapp - 0.20, xv_vdd + 0.20, y_vdd_m4 + 0.20))
            add_via3(xv_vdd, y_vdd_m4)
            strap_count['VDD'] += 1
        # VSS strap: M1 (y_tapn) -> Via1 -> M2 -> Via2 -> M3 -> Via3 -> M4 (y_vss_m4)
        if (ox + 1.0 <= xv_vss <= ox + r.active_width - 0.35
                and not has_hit(35, xv_vss - 0.13, y_tapn - 0.13, xv_vss + 0.13, y_tapn + 0.13, margin=0.35)
                and not has_hit(36, xv_vss - 0.20, y_tapn - 0.20, xv_vss + 0.20, y_tapn + 0.20, margin=0.35)
                and not has_hit(42, xv_vss - 0.20, y_tapn - 0.20, xv_vss + 0.20, y_vss_m4 + 0.20, margin=0.45)
                and not has_hit(40, xv_vss - 0.13, y_vss_m4 - 0.13, xv_vss + 0.13, y_vss_m4 + 0.13, margin=0.45)
                and not has_hit(38, xv_vss - 0.13, y_tapn - 0.13, xv_vss + 0.13, y_tapn + 0.13, margin=0.45)):
            top.shapes(li_m1).insert(box_um(xv_vss - 0.20, y_tapn - 0.20, xv_vss + 0.20, y_tapn + 0.20))
            top.shapes(li_v1).insert(box_um(xv_vss - 0.13, y_tapn - 0.13, xv_vss + 0.13, y_tapn + 0.13))
            add_via2(xv_vss, y_tapn)
            top.shapes(li_m3).insert(box_um(xv_vss - 0.20, y_tapn - 0.20, xv_vss + 0.20, y_vss_m4 + 0.20))
            add_via3(xv_vss, y_vss_m4)
            strap_count['VSS'] += 1

print(f"  Added subcell power/ground M3 straps: {strap_count}")

# 2d. Prune uncontacted pt_slicer_dcf_taps squares that violate clearance to expanded V12 subcells,
# AND upgrade clear inter-row dcf_taps squares into contacted VSS substrate ties connected on M3 to the row M4 VSS bars!
dcf = ly.cell('pt_slicer__pt_slicer_dcf_taps')
dcf_boxes = []
li_dcf_comp = ly.find_layer(22, 0)
li_dcf_pp   = ly.find_layer(31, 0)
for sh in dcf.shapes(li_dcf_comp).each():
    b = sh.bbox()
    dcf_boxes.append((b.left * dbu, b.bottom * dbu, b.right * dbu, b.top * dbu))

# Clear dcf_taps and partition into clean squares; upgrade spaced inter-row ones into 0.01um-snapped contacted VSS ties!
dcf.clear()
clean_dcf = []
check_layers = [21, 22, 30, 32, 204, 115]
for (x1, y1, x2, y2) in dcf_boxes:
    if all(not has_hit(ln, x1, y1, x2, y2, margin=1.25) for ln in check_layers):
        clean_dcf.append((x1, y1, x2, y2))

m4_vss_ys = [52.37, 132.94, 213.51, 294.08, 347.70]
sub_ties_added = 0
kept_dcf_count = 0
last_tie_xy = []
for (x1, y1, x2, y2) in clean_dcf:
    w_d, h_d = round(x2 - x1, 3), round(y2 - y1, 3)
    cx, cy = round(0.5 * (x1 + x2), 2), round(0.5 * (y1 + y2), 2)
    yv = min(m4_vss_ys, key=lambda y0: abs(y0 - cy))
    ylo_m3, yhi_m3 = min(cy, yv) - 0.20, max(cy, yv) + 0.20
    can_tie = (
        w_d >= 0.58 and h_d >= 0.58 and abs(yv - cy) <= 32.0
        and not any(abs(cx - px) < 35.0 and abs(cy - py) < 22.0 for px, py in last_tie_xy)
        and all(not has_hit(ln, cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30, margin=1.25) for ln in check_layers)
        and not has_hit(34, cx - 0.20, cy - 0.20, cx + 0.20, cy + 0.20, margin=0.35)
        and not has_hit(35, cx - 0.13, cy - 0.13, cx + 0.13, cy + 0.13, margin=0.35)
        and not has_hit(36, cx - 0.20, cy - 0.20, cx + 0.20, cy + 0.20, margin=0.35)
        and not has_hit(38, cx - 0.13, cy - 0.13, cx + 0.13, cy + 0.13, margin=0.35)
        and not has_hit(42, cx - 0.20, ylo_m3, cx + 0.20, yhi_m3, margin=0.45)
        and not has_hit(40, cx - 0.13, yv - 0.13, cx + 0.13, yv + 0.13, margin=0.45)
    )
    if can_tie:
        top.shapes(li_comp).insert(box_um(cx - 0.30, cy - 0.30, cx + 0.30, cy + 0.30))
        top.shapes(li_pplus).insert(box_um(cx - 0.46, cy - 0.46, cx + 0.46, cy + 0.46))
        top.shapes(li_cont).insert(box_um(cx - 0.11, cy - 0.11, cx + 0.11, cy + 0.11))
        top.shapes(li_m1).insert(box_um(cx - 0.20, cy - 0.20, cx + 0.20, cy + 0.20))
        top.shapes(li_v1).insert(box_um(cx - 0.13, cy - 0.13, cx + 0.13, cy + 0.13))
        add_via2(cx, cy)
        top.shapes(li_m3).insert(box_um(cx - 0.20, ylo_m3, cx + 0.20, yhi_m3))
        add_via3(cx, yv)
        last_tie_xy.append((cx, cy))
        sub_ties_added += 1
    else:
        dcf.shapes(li_dcf_comp).insert(box_um(x1, y1, x2, y2))
        dcf.shapes(li_dcf_pp).insert(box_um(x1 - 0.16, y1 - 0.16, x2 + 0.16, y2 + 0.16))
        kept_dcf_count += 1
print(f"  dcf_taps: {len(dcf_boxes)} -> {kept_dcf_count} uncontacted + {sub_ties_added} contacted VSS substrate ties")

# Also bridge the left VSS M3 spine (x=3.25) continuously across all 5 rows (y=2.1 .. 347.9) if clear!
for y_a, y_b in ((52.37, 82.87), (132.94, 163.44), (213.51, 244.01), (294.08, 324.58)):
    if not has_hit(42, 3.05, y_a + 0.30, 3.45, y_b - 0.30, margin=0.35):
        top.shapes(li_m3).insert(box_um(3.05, y_a, 3.45, y_b))
print(f"  Added inter-row contacted VSS substrate ties: {sub_ties_added}")

v12_gds = OUT / 'slicer_v12.gds'
ly.write(str(v12_gds))

# 2e. Verify 0.000 um bbox delta and 0.0 um^2 XOR on M4, Via4, M5, M5.label!
v11_ly = pya.Layout()
v11_ly.read(str(WRX / 'generated/slicer.gds'))
b11 = v11_ly.cell('pt_slicer').bbox()
b12 = ly.cell('pt_slicer').bbox()
bbox11 = [round(b11.left*dbu, 4), round(b11.bottom*dbu, 4), round(b11.right*dbu, 4), round(b11.top*dbu, 4)]
bbox12 = [round(b12.left*dbu, 4), round(b12.bottom*dbu, 4), round(b12.right*dbu, 4), round(b12.top*dbu, 4)]
print(f"  V11 bbox={bbox11}  V12 bbox={bbox12}  exact_match={bbox11 == bbox12}")
assert bbox11 == bbox12, f"Bbox mismatch: {bbox11} vs {bbox12}"

for lnum, ldt, lname in ((46, 0, 'M4'), (41, 0, 'Via4'), (81, 0, 'M5')):
    r11 = pya.Region(v11_ly.cell('pt_slicer').begin_shapes_rec(v11_ly.find_layer(lnum, ldt)))
    r12 = pya.Region(ly.cell('pt_slicer').begin_shapes_rec(ly.find_layer(lnum, ldt)))
    xor_a = (r11 ^ r12).area() * (dbu ** 2)
    print(f"  Layer {lname} ({lnum}/{ldt}) XOR area = {xor_a:.6f} um^2")
    assert xor_a == 0.0, f"Non-zero XOR on {lname}: {xor_a}"

print("\n--- Step 3: Full Top-Level Magic 8.3.678 DRC & Netgen LVS ---")
mdir = OUT / 'top_check'
mdir.mkdir()
shutil.copy(v12_gds, mdir / 'slicer_v12.gds')
(mdir / 'top_drc_lvs.tcl').write_text('\n'.join([
    'crashbackups stop',
    'gds read slicer_v12.gds',
    'load pt_slicer',
    'select top cell',
    'drc euclidean on',
    'drc style drc(full)',
    'drc check',
    'drc catchup',
    'set f [open drc-count.txt w]', 'puts $f [drc list count total]', 'close $f',
    'set f [open drc-why.txt w]', 'puts $f [drc listall why]', 'close $f',
    'flatten pt_slicer_flat',
    'load pt_slicer_flat',
    'select top cell',
    'extract all',
    'ext2spice lvs',
    'ext2spice subcircuit top on',
    'ext2spice -o pt_slicer.lvs.spice',
    'quit -noprompt'
]) + '\n')
run_magic(mdir, 'top_drc_lvs.tcl')
top_drc = (mdir / 'drc-count.txt').read_text().strip()
top_why = (mdir / 'drc-why.txt').read_text().strip()
print(f"  Top-level Magic DRC = '{top_drc}' (why='{top_why[:300]}')")

# Build V12 top schematic (including the 88 existing antenna diodes from V11 slicer.lvs.spice)
import slicer_compact as sc
ant_lines = [l.strip() for l in (WRX / 'generated/slicer.lvs.spice').read_text().splitlines() if l.strip().startswith('D')]

# Build flattened intended netlist from CELLS_V12
flat_v12 = []
defs_v12 = {n: CELLS_V12[n]() for n in CELLS_V12}
for inst, k, q, t in sc.PLAN:
    pass
top_insts = [('XCTL', 'ws_ctl', ['slicer_en', 'CKP0', 'enb', 'QCK', 'VDD_WIRE_SW', 'VSS'])]
for e in ('e0', 'e1', 'e2', 'e3'):
    top_insts.append((f'XA{e[1]}', 'ws_aux', [f'vsel_{e}_0', f'vsel_{e}_1', 'VTAP', 'VTAN', 'VTBP', 'VTBN', f'axn_{e}', f'axp_{e}',
                                              'VDD_WIRE_SW', 'VSS']))
for inst, k, q, t in sc.PLAN:
    m = dict(CK=f'CKP{(k + 4) % 8}', INP='SL_P', INN='SL_N', ENB='enb', Q=q, VDD='VDD_WIRE_SW', VSS='VSS',
             AXN=f'axn_{t}', AXP=f'axp_{t}')
    m.update({f'T{b[0].upper()}{b[1]}': f'trim_{t}_{b}' for b in sc.TRIM_BITS})
    cell = 'ws_sae' if t.startswith('e') else 'ws_sa'
    top_insts.append((f'X{inst}', cell, [m[p] for p in defs_v12[cell][1]]))

for inst, cell, conns in top_insts:
    ports_c, net_c = defs_v12[cell][1], defs_v12[cell][2]
    mc = dict(zip(ports_c, conns))
    for line in net_c:
        tok = line.split()
        name, nodes, rest = tok[0], tok[1:5], tok[5:]
        nodes = [mc.get(x, f'{inst[1:].lower()}_{x}') for x in nodes]
        flat_v12.append(' '.join([f'{name}_{inst[1:]}'] + nodes + rest))

lvs_spice_txt = (mdir / 'pt_slicer.lvs.spice').read_text().replace('pt_slicer_flat', 'pt_slicer')
(mdir / 'pt_slicer.lvs.spice').write_text(lvs_spice_txt)

sch_top = (f'.subckt pt_slicer {" ".join(sc.TOP_PORTS)}\n'
           + '\n'.join(flat_v12) + '\n'
           + '\n'.join(ant_lines) + '\n'
           + '.ends pt_slicer\n')
(mdir / 'schematic_with_diodes.spice').write_text(sch_top)
subprocess.run([str(NETGEN_BIN), '-batch', 'lvs', 'pt_slicer.lvs.spice pt_slicer', 'schematic_with_diodes.spice pt_slicer',
                str(NETGEN_SETUP), 'lvs_top.txt'], cwd=mdir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
lvs_top_txt = (mdir / 'lvs_top.txt').read_text()
ok_top_lvs = 'Circuits match uniquely' in lvs_top_txt and 'Property errors were found' not in lvs_top_txt
print(f"  Top-level Netgen LVS = {ok_top_lvs}")
if not ok_top_lvs:
    print(lvs_top_txt[-1500:])
    raise SystemExit(1)

print("\n--- Step 4: Full Magic 8.3.678 R+C Extraction (rcx.py diag + fixcap) ---")
rcx_dir = OUT / 'rcx'
(rcx_dir / 'c').mkdir(parents=True)
(rcx_dir / 'r').mkdir(parents=True)
shutil.copy(v12_gds, rcx_dir / 'c/in.gds')
shutil.copy(v12_gds, rcx_dir / 'r/in.gds')

common = """crashbackups stop
drc off
gds read in.gds
load pt_slicer
flatten pt_slicer_flat
load pt_slicer_flat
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
(rcx_dir / 'c/conly.tcl').write_text(common + 'extract no resistance\nextract all\n' + tail + 'ext2spice -o conly.spice\nquit -noprompt\n')
(rcx_dir / 'r/rc.tcl').write_text(common + """extract do resistance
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

run_magic(rcx_dir / 'c', 'conly.tcl')
run_magic(rcx_dir / 'r', 'rc.tcl')

shorted = [l.strip() for f in ('c/conly.tcl.log', 'r/rc.tcl.log') for l in (rcx_dir / f).read_text(errors='replace').splitlines() if 'electrically shorted' in l]
assert not shorted, f"Electrically shorted ports: {shorted}"

conly = (rcx_dir / 'c/conly.spice').read_text()
full  = (rcx_dir / 'r/full.rc.spice').read_text()
fixed, info = fixcap(conly, full)
fixed = re.sub(r'\bpt_slicer_flat\b', 'pt_slicer', fixed)
conly = re.sub(r'\bpt_slicer_flat\b', 'pt_slicer', conly)
L_rc = joined(fixed)
k_sub = next(i for i, l in enumerate(L_rc) if l.lower().startswith('.subckt'))
pf = L_rc[k_sub].split()[2:]
pr = list(sc.TOP_PORTS)
assert sorted(pr) == sorted(pf), f"Port mismatch: {set(pr)^set(pf)}"
L_rc[k_sub] = ' '.join(['.subckt', 'pt_slicer'] + pr)
rc_out = OUT / 'slicer_v12.rc.spice'
rc_out.write_text('\n'.join(L_rc) + '\n')
st, gcf = netstats('\n'.join(L_rc))
print("  R+C stats:", json.dumps(st))
print("  fixcap:", json.dumps(info))
