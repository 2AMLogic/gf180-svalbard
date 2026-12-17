import sys, os, re, json, shutil, hashlib, subprocess
from pathlib import Path
from collections import defaultdict
import numpy as np

REPO = Path('/Users/rwalters/2am/gf180-svalbard/.loom/worktrees/v12-wired-ledger')
PROJ = REPO / 'projects/programmable_transceiver_platform'
WRX  = PROJ / 'analog/wired_rx'
TIM  = PROJ / 'analog/timing'
PDK_ROOT = Path('/Users/rwalters/pdks/pdk-root')
MAGIC_BIN = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/tools/magic/bin/magic')
MAGICRC = PDK_ROOT / 'gf180mcuD/libs.tech/magic/gf180mcuD.magicrc'
KLAYOUT_BIN = Path('/Users/rwalters/.local/bin/klayout')
NETGEN_BIN = Path('/usr/local/bin/netgen')
NETGEN_SETUP = PDK_ROOT / 'gf180mcuD/libs.tech/netgen/gf180mcuD_setup.tcl'

SCR = Path('/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-wired-PSN1jI/v12_build')
if SCR.exists():
    shutil.rmtree(SCR)
SCR.mkdir(parents=True)

sys.path.insert(0, str(WRX))
sys.path.append(str(TIM))
import fastcells as fc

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
    """Enhanced wrx_compact.Row for V12 pt_slicer:
    1. Segmented psubdiffcont and nsubdiffcont (1.0 um cuts on 1.5 um pitch) so Magic extresist anchors
       both N-well and P-substrate uniformly every 1.5 um instead of a single x=width/2 centroid!
    2. Parallel Metal2 bar along y_tapn (VSS bottom rail, via1 every 3.0 um) for ultra-low (<0.5 ohm) VSS rail R.
    3. Support for PMOS gates tied directly to tap_p ('VDD') via local polycontact above wp=6.0 pdiff + Metal2 jump over VSA!
    4. Support for gate_pc_dy ({'INP': +0.875}) to match SL_P and SL_N gate resistance (<1 ohm delta) and symmetric_left_ext
       ({'INP', 'INN'}) so ws_sa has identical symmetric SL_P/SL_N M2 crossing over 1pa and 4pb as ws_sae!
    """
    def __init__(self, name, cols, rail_n='VSS', rail_p='VDD', tap_n='VSS', tap_p='VDD', ports=(), wn=2.0, wp=4.0,
                 fixed_tracks=False, left_ports=(), gate_pc_dy=None, symmetric_left_ext=()):
        self.name, self.cols, self.ports = name, cols, list(ports)
        self.rail_n, self.rail_p, self.tap_n, self.tap_p = rail_n, rail_p, tap_n, tap_p
        self.wn, self.wp = wn, wp
        self.fixed_tracks = fixed_tracks
        self.left_ports = tuple(left_ports)
        self.gate_pc_dy = gate_pc_dy or {}
        self.symmetric_left_ext = set(symmetric_left_ext)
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

        # --- Segmented multi-point substrate and N-well tap contacts + M1/M2 VSS bottom strap ---
        self.rect('metal1', 0, y_tapn - RAIL_W / 2, width, y_tapn + RAIL_W / 2)
        self.rect('psubdiff', 0.45, y_tapn - 0.25, width - 0.45, y_tapn + 0.25)
        # Parallel Metal2 VSS strap along y_tapn with periodic Via1 ties!
        self.rect('metal2', 0, y_tapn - 0.25, width, y_tapn + 0.25)
        cx_cut = 0.55
        while cx_cut + 0.90 <= width - 0.55:
            self.rect('psubdiffcont', cx_cut, y_tapn - 0.115, cx_cut + 0.90, y_tapn + 0.115)
            cx_cut = s(cx_cut + 1.45)
        if cx_cut + 0.23 <= width - 0.55:
            self.rect('psubdiffcont', cx_cut, y_tapn - 0.115, width - 0.55, y_tapn + 0.115)
        vx = 0.9
        while vx <= width - 0.6:
            self.via1(vx, y_tapn)
            vx = s(vx + 3.0)

        if sep_rail_n:
            self.rect('metal1', 0, y_railn - RAIL_W / 2, width, y_railn + RAIL_W / 2)
        self.rect('nwell', -0.3, ynw, width + 0.3, top + 0.6)
        self.rect('metal1', 0, y_tapp - RAIL_W / 2, width, y_tapp + RAIL_W / 2)
        self.rect('nsubdiff', 0.45, y_tapp - 0.25, width - 0.45, y_tapp + 0.25)
        cx_cut = 0.55
        while cx_cut + 0.90 <= width - 0.55:
            self.rect('nsubdiffcont', cx_cut, y_tapp - 0.115, cx_cut + 0.90, y_tapp + 0.115)
            cx_cut = s(cx_cut + 1.45)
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

        # Gates (including PMOS gates tied directly to tap_p == 'VDD'!)
        for i, c in enumerate(cols):
            if c['k'] != 'g': continue
            segs = []
            nn = c.get('netn', c.get('net') if c.get('n', True) else None)
            pn = c.get('netp', c.get('net') if c.get('p', True) else None)
            if pn == self.tap_p and not nn:
                # Tied-off PMOS dummy gate (e.g. pxa/pxb in ws_sa, wp=6.0 < wp_max=8.0):
                # polycontact placed above wp=6.0 on the outer contact side (c('-', 'x'), also wp=6.0) + M2 jump over VSA to y_tapp!
                yj = s(yp0 + wp[i] + 1.05)  # e.g. yp0 + 7.05 (1.05 um above 6.0 pdiff, 2.25 um below y_railp = yp0 + 9.3)
                # Find the adjacent contact column whose wp == wp[i] (the outer 'x' contact!)
                outer_j = i - 1 if (i > 0 and cols[i-1]['k'] == 'c' and wp[i-1] <= wp[i]) else i + 1
                self.spots.append(outer_j)
                xc = x[outer_j]
                self.rect('polysilicon', x[i] - L / 2, yp0 - 0.22, x[i] + L / 2, yj + 0.18)
                self.rect('polysilicon', min(x[i], xc) - 0.18, yj - 0.18, max(x[i], xc) + 0.18, yj + 0.18)
                self.rect('polycontact', xc - 0.115, yj - 0.115, xc + 0.115, yj + 0.115)
                self.via1(xc, yj)
                self.rect('metal2', xc - 0.2, yj, xc + 0.2, y_tapp)
                self.via1(xc, y_tapp)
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
                hi = width + 0.6 + 0.9 * self.ports.index(n)
                pins[n] = (s(hi), track[n])
            if hi > lo:
                self.rect('metal2', lo - 0.2, track[n] - TRACK_W / 2, hi + 0.2, track[n] + TRACK_W / 2)
            if xs:
                self.track_starts = getattr(self, 'track_starts', {})
                self.track_starts[n] = (lo, track[n])
        self.active_width = s(width)
        self.width = s(width + (0.9 * len(self.ports) + 0.9 if self.ports else 0))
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

# --- Define V12 ws_sa, ws_sae, ws_ctl, ws_aux ---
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

    # Place cb3ob right after nor2('3ob', ...) so 3ob gets both the matched 0.5u NMOS gate AND matched M2 track span as 2oa!
    cb3_cols = [c('VSS', '-'), g('3ob', None, 0.5), c('VSS', '-')]
    stages = [
        nor2('2oa', 'lqb', 'lq', 'la', 4, 4, True),
        nor2('3ob', 'lq', 'lqb', 'lb', 4, 4, True),
        (cb3_cols, []),
        nor2('lqb', 'ENB', 'o1', 'lo', 2, 4),
        nor2('lq', 'ENB', 'o1d', 'ld', 2, 4),
        inv('o1', 'o2', 'b1', 4, 8),
        inv3('o2', 'Q', 'b2', 4, 8),
    ]
    for cc, nn in stages:
        cols += [BRK] + cc
        net += nn

    # BOTH ws_sae (aux=True, gates=AXN/AXP) AND ws_sa (aux=False, gates=VDD) get mirror-symmetric pxa/pxb on 1pa/4pb!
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
    row = RowV12('ws_sae' if aux else 'ws_sa', cols, rail_p='VSA', tap_p='VDD', ports=ports, wn=2, wp=8,
                 fixed_tracks=True,
                 left_ports=('INP', 'INN') if aux else (),
                 gate_pc_dy={'INP': 0.875},
                 symmetric_left_ext=('INP', 'INN') if not aux else ())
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
    return RowV12('ws_ctl', cols, ports=ports, wn=2, wp=4, fixed_tracks=False), ports + ['VDD', 'VSS'], net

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
    row = RowV12('ws_aux', cols, ports=ports, wn=1, wp=2, fixed_tracks=True)
    order = ['SA0', 'SA1', 'enab', 's1b', 's0b', 'VTAN', 'VTBN', 'VTAP', 'VTBP', 'AXN', 'AXP', 'pu1', 'pu2', 'ena', 's1n']
    row._track_index = {n: k for k, n in enumerate(order)}
    return row, ports + ['VDD', 'VSS'], net

CELLS_V12 = dict(ws_sa=lambda: sa_v12(False), ws_sae=lambda: sa_v12(True), ws_ctl=ctl_v12, ws_aux=aux_v12)

cell_meta = {}
for cname, fn in CELLS_V12.items():
    row, ports, net = fn()
    row.build()
    cdir = SCR / 'cells' / cname
    row.emit(cdir, ports)
    run_magic(cdir, 'layout.tcl')
    (cdir / 'check.tcl').write_text('\n'.join([
        'crashbackups stop', f'load {cname}', 'select top cell',
        'drc euclidean on', 'drc style drc(full)', 'drc check', 'drc catchup',
        'set f [open drc-count.txt w]', 'puts $f [drc list count total]', 'close $f',
        'set f [open drc-details.txt w]', 'puts $f [drc listall why]', 'close $f',
        'extract all', 'ext2spice lvs', f'ext2spice -o {cname}.lvs.spice',
        f'gds write {cname}.gds', 'quit -noprompt'
    ]) + '\n')
    run_magic(cdir, 'check.tcl')
    drc_cnt = (cdir / 'drc-count.txt').read_text().strip()
    drc_why = (cdir / 'drc-details.txt').read_text().strip()
    sch = f'.subckt {cname} {" ".join(ports)}\n' + '\n'.join(net) + f'\n.ends {cname}\n'
    (cdir / 'schematic.spice').write_text(sch)
    subprocess.run([str(NETGEN_BIN), '-batch', 'lvs', f'{cname}.lvs.spice {cname}', f'schematic.spice {cname}',
                    str(NETGEN_SETUP), 'lvs.txt'], cwd=cdir, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lvs_txt = (cdir / 'lvs.txt').read_text()
    ok_lvs = 'Circuits match uniquely' in lvs_txt and 'Property errors were found' not in lvs_txt
    cell_meta[cname] = {
        'active_width': row.active_width,
        'width': row.width,
        'top': row.top,
        'pins': row.pins,
        'rails': row.rails,
        'drc_raw': drc_cnt,
        'drc_why': drc_why[:300],
        'lvs_ok': ok_lvs,
        'devices': len(net),
    }
    print(f"[{cname}] active_w={row.active_width} total_w={row.width} h={row.top} DRC='{drc_cnt}' LVS={ok_lvs} ({len(net)} devs)")
    if drc_why:
        print("  DRC WHY:", drc_why[:500])
    if not ok_lvs:
        print("  LVS TAIL:", lvs_txt[-1000:])
(SCR / 'cells_meta.json').write_text(json.dumps(cell_meta, indent=2))
