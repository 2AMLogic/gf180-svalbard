#!/usr/bin/env python3
"""Correct-by-construction builder for V14 low-power 85C standalone pt_rxmix_lorst_v14.gds:
- Ultra-lean V_GS/R reference (~22 uA/branch -> <= 0.28 mA muted FF85; 0.0002 mA disabled; zero floating mute/dis islands!)
- Input AC-coupled (6.2u x 6.0u = 74.4 fF MIM) + Feedforward 9.3:7.0 push-push envelope squelch with MOS decaps (XMC_VBG, XMC_PK)
- Process-adaptive split-floor SS-boosted 3-stage co-located wide-BW NMOS-only CML preamp (co-located in Row 1 -> ~4.5 fF/node!)
- All-NMOS Class-AB Complementary Totem-Pole Push-Pull Output Driver (XNT4P/N + AC-coupled nb4-mirrored XNB4P/N -> zero slow pfet_03v3!)
- Vth-tracking Zero-VDD-Walk AC-Coupled Output Gate Restorer (XCOUT_P/N 6.2u x 12.2u = 151.3 fF MIM + XMN_GBD diode-referenced poly divider + 0.00V mute clamp!)
- Verified against Magic 8.3.678 DRC (COUNT = 0), KLayout gf180mcu.drc (main = 0, antenna = 0), and Netgen LVS.
"""
import collections
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
GDS_DIR = HERE / 'gds'
SPICE_DIR = HERE / 'spice'
GDS_DIR.mkdir(parents=True, exist_ok=True)
SPICE_DIR.mkdir(parents=True, exist_ok=True)

HOST_PDK = Path(os.environ.get('PDK_ROOT', '/Users/rwalters/pdks/pdk-root')) / 'gf180mcuD'
KLAYOUT_BIN = os.environ.get('KLAYOUT', '/Users/rwalters/.local/bin/klayout')
NETGEN_BIN = os.environ.get('NETGEN', '/usr/local/bin/netgen')
MAGIC_IMAGE = 'hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'

GRID = 0.005


def snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


def iu(v: float) -> int:
    return int(round(v / GRID))


def parse_mag_rects(path: Path) -> dict:
    layer, out = None, {}
    for line in path.read_text().splitlines():
        if line.startswith('<< '):
            layer = line[3:-3]
        elif line.startswith('rect ') and layer not in ('checkpaint', 'properties'):
            out.setdefault(layer, []).append([float(v) * GRID for v in line.split()[1:5]])
    return out


class Draw:
    def __init__(self):
        self.cmds = []

    def rect(self, layer: str, x1: float, y1: float, x2: float, y2: float):
        x1, x2 = sorted((snap(x1), snap(x2)))
        y1, y2 = sorted((snap(y1), snap(y2)))
        if x2 - x1 < 0.005 or y2 - y1 < 0.005:
            return
        self.cmds.append(f'box values {iu(x1)} {iu(y1)} {iu(x2)} {iu(y2)}')
        self.cmds.append(f'paint {layer}')

    def via12(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal1', x - 0.19, y - 0.19, x + 0.19, y + 0.19)
        self.rect('via1',   x - 0.13, y - 0.13, x + 0.13, y + 0.13)
        self.rect('metal2', x - 0.20, y - 0.22, x + 0.20, y + 0.22)

    def via23(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal2', x - 0.20, y - 0.22, x + 0.20, y + 0.22)
        self.rect('via2',   x - 0.14, y - 0.14, x + 0.14, y + 0.14)
        self.rect('metal3', x - 0.20, y - 0.22, x + 0.20, y + 0.22)

    def via34(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal3', x - 0.20, y - 0.22, x + 0.20, y + 0.22)
        self.rect('via3',   x - 0.14, y - 0.14, x + 0.14, y + 0.14)
        self.rect('metal4', x - 0.22, y - 0.18, x + 0.22, y + 0.18)

    def via45(self, x: float, y: float):
        x, y = snap(x), snap(y)
        self.rect('metal4', x - 0.24, y - 0.18, x + 0.24, y + 0.18)
        self.rect('via4',   x - 0.14, y - 0.14, x + 0.14, y + 0.14)
        self.rect('metal5', x - 0.25, y - 0.25, x + 0.25, y + 0.25)


def _rchain(prefix: str, n1: str, n2: str, nseg: int, lseg: float = 5.4) -> str:
    lines = []
    for i in range(nseg):
        a = n1 if i == 0 else f'{prefix}_m{i}'
        b = n2 if i == nseg - 1 else f'{prefix}_m{i+1}'
        lines.append(f'{prefix}_{i} {a} {b} VSS ppolyf_u_1k r_width=1.0u r_length={lseg}u')
    return '\n'.join(lines)


def _fpar(prefix: str, d: str, g: str, s: str, b: str, mod: str, w: float, n: int, l: float = 0.28) -> str:
    return '\n'.join(
        f'{prefix}_{i} {d} {g} {s} {b} {mod} w={w:g}u l={l:.2f}u'
        for i in range(n)
    )


SPICE_REF = f"""* pt_rxmix_lorst_v14 low-power 85C AC-coupled All-NMOS 3-CML + Totem-Pole + Vth-Tracking LO restorer with deterministic LO-muted squelch
.subckt pt_rxmix_lorst lo_p lo_n lo_gp lo_gn enb VDD VSS
* 1. Enable inverter: enb=0 -> en_l=VDD (active); enb=VDD -> en_l=0 (disabled)
XINV_EN_P en_l enb VDD VDD pfet_03v3 w=2.0u l=0.28u
XINV_EN_N en_l enb VSS VSS nfet_03v3 w=1.0u l=0.28u

* 2. Ultra-lean V_GS/R reference (~22 uA/branch -> <= 0.28 mA muted FF85; 0.0002 mA disabled)
XMP_BSW  vbh   enb   VDD VDD pfet_03v3 w=6.0u l=0.28u
{_rchain('XRB', 'vbh', 'nb_g', 17, 5.3)}
XMN_B1   nb_g  vb1   VSS VSS nfet_03v3 w=3.0u l=0.50u
XMP_BREF pb    pb    vbh VDD pfet_03v3 w=5.0u l=0.50u
XMP_BOFF pb    en_l  VDD VDD pfet_03v3 w=1.5u l=0.28u
XMN_B2   pb    nb_g  vb1 VSS nfet_03v3 w=5.0u l=0.50u
{_rchain('XRS', 'vb1', 'VSS', 6, 5.2)}
XMN_GDIS nb_g  enb   VSS VSS nfet_03v3 w=1.0u l=0.28u

* Sacred resistive divider: vbg = 0.692 * VDD; v_ffg = 0.346 * VDD
{_rchain('XRVBG_HI', 'vbh',   'vbg',   8, 5.4)}
{_rchain('XRVBG_MD', 'vbg',   'v_ffg', 9, 5.4)}
{_rchain('XRVBG_LO', 'v_ffg', 'vbg_s', 9, 5.4)}
XMN_VBGS vbg_s en_l  VSS VSS nfet_03v3 w=3.0u l=0.28u
XMN_VBGD vbg   enb   VSS VSS nfet_03v3 w=1.0u l=0.28u
XMC_VBG  VSS   vbg   VSS VSS nfet_03v3 w=4.0u l=1.50u

* Dedicated un-modulated squelch & CML-floor mirror nb_sq
XMP_NBSQ  nbsq_s pb   vbh   VDD pfet_03v3 w=2.5u l=0.50u
XMN_NBSQS nbsq_s en_l nb_sq VSS nfet_03v3 w=2.5u l=0.28u
XMN_SQREF nb_sq nb_sq VSS   VSS nfet_03v3 w=2.5u l=0.50u
XMN_SQOFF nb_sq enb   VSS   VSS nfet_03v3 w=1.0u l=0.28u

* Process-adaptive SS-boosted main mirror nb (gated by sq_b -> 0.00 uA in mute!)
{_fpar('XMP_NB', 'nb_sw', 'pb', 'vbh', 'VDD', 'pfet_03v3', 4.6, 4, 0.50)}
XMN_NBSW  nb_sw sq_b    nb  VSS nfet_03v3 w=4.5u l=0.28u
XMN_FFSUB nb    v_ffg   VSS VSS nfet_03v3 w=1.75u l=0.50u
XMN_BREF  nb    nb      VSS VSS nfet_03v3 w=5.0u l=0.50u
XMN_BOFF  nb    mute_hi VSS VSS nfet_03v3 w=1.5u l=0.28u

* 3. Input AC-coupling (74.4 fF MIM) + Feedforward 9.3:7.0 push-push envelope squelch
XCIN_P in1p lo_p cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=6.0u
XCIN_N in1n lo_n cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=6.0u
{_rchain('XRIN1P', 'in1p', 'vbg', 4, 5.4)}
{_rchain('XRIN1N', 'in1n', 'vbg', 4, 5.4)}

XMN_PKP      VDD   in1p  v_pk  VSS nfet_03v3 w=3.5u l=0.28u
XMN_PKN      VDD   in1n  v_pk  VSS nfet_03v3 w=3.5u l=0.28u
XMN_PK_TAIL  v_pk  nb_sq VSS   VSS nfet_03v3 w=1.2u l=0.50u
XMN_PK_DIS   v_pk  enb   VSS   VSS nfet_03v3 w=1.0u l=0.28u
XMC_PK       VSS   v_pk  VSS   VSS nfet_03v3 w=4.5u l=1.80u

{_fpar('XMN_REF', 'VDD', 'vbg', 'v_ref', 'VSS', 'nfet_03v3', 4.65, 2)}
XMN_REF_TAIL v_ref nb_sq VSS   VSS nfet_03v3 w=1.2u l=0.50u
XMN_REF_DIS  v_ref enb   VSS   VSS nfet_03v3 w=1.0u l=0.28u

XMP_CTAIL  cmp_t  pb     vbh   VDD pfet_03v3 w=2.8u l=0.50u
XMP_CM     cmp_m  v_ref  cmp_t VDD pfet_03v3 w=5.0u l=0.50u
XMP_CO     sq_raw v_pk   cmp_t VDD pfet_03v3 w=5.0u l=0.50u
XMN_CM     cmp_m  cmp_m  VSS   VSS nfet_03v3 w=2.5u l=0.50u
XMN_CO     sq_raw cmp_m  VSS   VSS nfet_03v3 w=2.5u l=0.50u
XMN_CM_DIS cmp_m  enb    VSS   VSS nfet_03v3 w=1.0u l=0.28u
XMN_SQ_DIS sq_raw enb    VSS   VSS nfet_03v3 w=1.0u l=0.28u

XNOR_SQ_P1 sq_pmid enb    VDD     VDD pfet_03v3 w=3.0u l=0.28u
XNOR_SQ_P2 sq_b    sq_raw sq_pmid VDD pfet_03v3 w=3.0u l=0.28u
XNOR_SQ_N1 sq_b    sq_raw VSS     VSS nfet_03v3 w=1.0u l=0.28u
XNOR_SQ_N2 sq_b    enb    VSS     VSS nfet_03v3 w=1.0u l=0.28u
XINV_SQ2_P mute_hi sq_b   VDD     VDD pfet_03v3 w=4.0u l=0.28u
XINV_SQ2_N mute_hi sq_b   VSS     VSS nfet_03v3 w=2.0u l=0.28u

* 4. 3-stage split-floor SS-boosted co-located wide-BW NMOS CML preamp
{_fpar('XMP_HCML', 'vdd_cml', 'enb', 'VDD', 'VDD', 'pfet_03v3', 6.0, 4)}
XMN_CMLDIS vdd_cml enb VSS VSS nfet_03v3 w=1.0u l=0.28u

XRL1P vdd_cml a1p VSS ppolyf_u_1k r_width=1.0u r_length=3.65u
XRL1N vdd_cml a1n VSS ppolyf_u_1k r_width=1.0u r_length=3.65u
{_fpar('XN1P',  'a1n',  'in1p',  's1t',  'VSS', 'nfet_03v3', 4.2,  2)}
{_fpar('XN1N',  'a1p',  'in1n',  's1t',  'VSS', 'nfet_03v3', 4.2,  2)}
{_fpar('XMT1',  't1_d', 'nb',    'VSS',  'VSS', 'nfet_03v3', 6.0,  4, 0.50)}
{_fpar('XMT1F', 't1_d', 'nb_sq', 'VSS',  'VSS', 'nfet_03v3', 5.25, 2, 0.50)}
{_fpar('XMT1S', 's1t',  'sq_b',  't1_d', 'VSS', 'nfet_03v3', 6.0,  2)}

XRL2P vdd_cml a2p VSS ppolyf_u_1k r_width=1.0u r_length=3.25u
XRL2N vdd_cml a2n VSS ppolyf_u_1k r_width=1.0u r_length=3.25u
{_fpar('XN2P',  'a2n',  'a1p',   's2t',  'VSS', 'nfet_03v3', 4.6,  2)}
{_fpar('XN2N',  'a2p',  'a1n',   's2t',  'VSS', 'nfet_03v3', 4.6,  2)}
{_fpar('XMT2',  't2_d', 'nb',    'VSS',  'VSS', 'nfet_03v3', 6.24, 5, 0.50)}
{_fpar('XMT2F', 't2_d', 'nb_sq', 'VSS',  'VSS', 'nfet_03v3', 5.7,  2, 0.50)}
{_fpar('XMT2S', 's2t',  'sq_b',  't2_d', 'VSS', 'nfet_03v3', 6.0,  2)}

XRL3P vdd_cml a3p VSS ppolyf_u_1k r_width=1.0u r_length=2.85u
XRL3N vdd_cml a3n VSS ppolyf_u_1k r_width=1.0u r_length=2.85u
{_fpar('XN3P',  'a3n',  'a2p',   's3t',  'VSS', 'nfet_03v3', 5.6,  2)}
{_fpar('XN3N',  'a3p',  'a2n',   's3t',  'VSS', 'nfet_03v3', 5.6,  2)}
{_fpar('XMT3',  't3_d', 'nb',    'VSS',  'VSS', 'nfet_03v3', 6.2,  6, 0.50)}
{_fpar('XMT3F', 't3_d', 'nb_sq', 'VSS',  'VSS', 'nfet_03v3', 6.2,  2, 0.50)}
{_fpar('XMT3S', 's3t',  'sq_b',  't3_d', 'VSS', 'nfet_03v3', 6.0,  2)}

* 5. All-NMOS Class-AB Complementary Totem-Pole Output Driver
{_fpar('XMP_HDRV', 'vdd_drv', 'mute_hi', 'VDD', 'VDD', 'pfet_03v3', 6.0, 5)}
{_fpar('XMN_FDRV', 'vss_drv', 'sq_b',    'VSS', 'VSS', 'nfet_03v3', 6.0, 5)}

XMP_NB4    nb4_s pb      vbh VDD pfet_03v3 w=6.0u l=0.50u
XMN_NB4SW  nb4_s sq_b    nb4 VSS nfet_03v3 w=3.0u l=0.28u
XMN_NB4REF nb4   nb4     VSS VSS nfet_03v3 w=1.6u l=0.28u
XMN_NB4OFF nb4   mute_hi VSS VSS nfet_03v3 w=1.0u l=0.28u

XC3_P g4_bot_p a3n cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=6.0u
XC3_N g4_bot_n a3p cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=6.0u
{_rchain('XRB4P', 'g4_bot_p', 'nb4', 4, 5.0)}
{_rchain('XRB4N', 'g4_bot_n', 'nb4', 4, 5.0)}

{_fpar('XNT4P', 'vdd_drv', 'a3p',      'd4p',     'VSS', 'nfet_03v3', 6.0,  3)}
{_fpar('XNB4P', 'd4p',     'g4_bot_p', 'vss_drv', 'VSS', 'nfet_03v3', 4.8,  3)}
XMN4DPM d4p mute_hi VSS VSS nfet_03v3 w=2.5u l=0.28u

{_fpar('XNT4N', 'vdd_drv', 'a3n',      'd4n',     'VSS', 'nfet_03v3', 6.0,  3)}
{_fpar('XNB4N', 'd4n',     'g4_bot_n', 'vss_drv', 'VSS', 'nfet_03v3', 4.8,  3)}
XMN4DNM d4n mute_hi VSS VSS nfet_03v3 w=2.5u l=0.28u

* 6. Vth-Tracking Zero-VDD-Walk AC-Coupled Output Gate Restorer + 0.00V Mute Clamp
XCOUT_P lo_gp d4p cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=12.2u
XCOUT_N lo_gn d4n cap_mim_2f0_m4m5_noshield c_width=6.2u c_length=12.2u
XMP_GBH gb_top mute_hi VDD VDD pfet_03v3 w=5.0u l=0.28u
{_rchain('XRGB_H', 'gb_top',  'v_gbias', 3, 4.75)}
{_rchain('XRGB_L', 'v_gbias', 'gb_d',    3, 4.90)}
XMN_GBD    gb_d    gb_d    gb_bot VSS nfet_03v3 w=1.2u l=0.28u
XMN_GBF    gb_bot  sq_b    VSS    VSS nfet_03v3 w=4.5u l=0.28u
XMN_GBDIS  v_gbias mute_hi VSS    VSS nfet_03v3 w=1.5u l=0.28u
XMN_GBDDIS gb_d    mute_hi VSS    VSS nfet_03v3 w=1.0u l=0.28u
{_rchain('XRGP', 'lo_gp', 'v_gbias', 2, 4.5)}
{_rchain('XRGN', 'lo_gn', 'v_gbias', 2, 4.5)}
XN4PM lo_gp mute_hi VSS VSS nfet_03v3 w=3.0u l=0.28u
XN4NM lo_gn mute_hi VSS VSS nfet_03v3 w=3.0u l=0.28u
.ends
"""


def run_magic(work: Path, tcl_name: str) -> str:
    cmd = [
        'docker', 'run', '--rm', '--network', 'none', '--ulimit', 'nofile=1024:1024',
        '--entrypoint', '/foss/tools/bin/magic',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
        '-v', f'{work}:/work', '-w', '/work',
        MAGIC_IMAGE,
        '-dnull', '-noconsole', '-rcfile', '/foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc',
        f'/work/{tcl_name}',
    ]
    p = subprocess.run(cmd, capture_output=True, text=True)
    (work / f'{tcl_name}.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    return p.stdout + p.stderr


def main():
    (SPICE_DIR / 'pt_rxmix_lorst_v14.spice').write_text(SPICE_REF)
    work_ctx = tempfile.TemporaryDirectory(prefix='v14-lorst-build-')
    WORK = Path(work_ctx.name)
    try:
        (WORK / 'lorst_ref.spice').write_text(SPICE_REF)
        FET_OPTS = 'guard 1 topc 0 botc 1 full_metal 1 gate_to_polycont 0.6 gate_extension 0.8 diff_gate_space 0.3'
        PRIMS = {
            # PMOS (Row 2)
            'p_1p5_1':    ('mos',   f'gf180mcu::pfet_03v3 w 1.5 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_2_1':      ('mos',   f'gf180mcu::pfet_03v3 w 2.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_3_1':      ('mos',   f'gf180mcu::pfet_03v3 w 3.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_4_1':      ('mos',   f'gf180mcu::pfet_03v3 w 4.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_5_1':      ('mos',   f'gf180mcu::pfet_03v3 w 5.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_6_1':      ('mos',   f'gf180mcu::pfet_03v3 w 6.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'p_6_4':      ('mos',   f'gf180mcu::pfet_03v3 w 6.0 l 0.28 nf 4 {FET_OPTS}', 4),
            'p_6_5':      ('mos',   f'gf180mcu::pfet_03v3 w 6.0 l 0.28 nf 5 {FET_OPTS}', 5),
            'pb_2p5_1':   ('mos',   f'gf180mcu::pfet_03v3 w 2.5 l 0.50 nf 1 {FET_OPTS}', 1),
            'pb_2p8_1':   ('mos',   f'gf180mcu::pfet_03v3 w 2.8 l 0.50 nf 1 {FET_OPTS}', 1),
            'pb_4p6_4':   ('mos',   f'gf180mcu::pfet_03v3 w 4.6 l 0.50 nf 4 {FET_OPTS}', 4),
            'pb_5_1':     ('mos',   f'gf180mcu::pfet_03v3 w 5.0 l 0.50 nf 1 {FET_OPTS}', 1),
            'pb_6_1':     ('mos',   f'gf180mcu::pfet_03v3 w 6.0 l 0.50 nf 1 {FET_OPTS}', 1),
            # NMOS (Row 0 & Row 1)
            'n_1_1':      ('mos',   f'gf180mcu::nfet_03v3 w 1.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_1_2d':     ('mos2d', f'gf180mcu::nfet_03v3 w 1.0 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_1p2_1':    ('mos',   f'gf180mcu::nfet_03v3 w 1.2 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_1p5_2d':   ('mos2d', f'gf180mcu::nfet_03v3 w 1.5 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_1p6_1':    ('mos',   f'gf180mcu::nfet_03v3 w 1.6 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_2_1':      ('mos',   f'gf180mcu::nfet_03v3 w 2.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_2p5_1':    ('mos',   f'gf180mcu::nfet_03v3 w 2.5 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_3_1':      ('mos',   f'gf180mcu::nfet_03v3 w 3.0 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_3p5_1':    ('mos',   f'gf180mcu::nfet_03v3 w 3.5 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_4p2_2':    ('mos',   f'gf180mcu::nfet_03v3 w 4.2 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_4p8_3':    ('mos',   f'gf180mcu::nfet_03v3 w 4.8 l 0.28 nf 3 {FET_OPTS}', 3),
            'n_4p5_1':    ('mos',   f'gf180mcu::nfet_03v3 w 4.5 l 0.28 nf 1 {FET_OPTS}', 1),
            'n_4p6_2':    ('mos',   f'gf180mcu::nfet_03v3 w 4.6 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_4p65_2':   ('mos',   f'gf180mcu::nfet_03v3 w 4.65 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_5p6_2':    ('mos',   f'gf180mcu::nfet_03v3 w 5.6 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_6_2':      ('mos',   f'gf180mcu::nfet_03v3 w 6.0 l 0.28 nf 2 {FET_OPTS}', 2),
            'n_6_3':      ('mos',   f'gf180mcu::nfet_03v3 w 6.0 l 0.28 nf 3 {FET_OPTS}', 3),
            'n_6_5':      ('mos',   f'gf180mcu::nfet_03v3 w 6.0 l 0.28 nf 5 {FET_OPTS}', 5),
            'nb_1p2_2d':  ('mos2d', f'gf180mcu::nfet_03v3 w 1.2 l 0.50 nf 2 {FET_OPTS}', 2),
            'nb_1p75_1':  ('mos',   f'gf180mcu::nfet_03v3 w 1.75 l 0.50 nf 1 {FET_OPTS}', 1),
            'nb_2p5_1':   ('mos',   f'gf180mcu::nfet_03v3 w 2.5 l 0.50 nf 1 {FET_OPTS}', 1),
            'nb_2p5_2d':  ('mos2d', f'gf180mcu::nfet_03v3 w 2.5 l 0.50 nf 2 {FET_OPTS}', 2),
            'nb_3_1':     ('mos',   f'gf180mcu::nfet_03v3 w 3.0 l 0.50 nf 1 {FET_OPTS}', 1),
            'nb_5_1':     ('mos',   f'gf180mcu::nfet_03v3 w 5.0 l 0.50 nf 1 {FET_OPTS}', 1),
            'nb_5p25_2':  ('mos',   f'gf180mcu::nfet_03v3 w 5.25 l 0.50 nf 2 {FET_OPTS}', 2),
            'nb_5p7_2':   ('mos',   f'gf180mcu::nfet_03v3 w 5.7 l 0.50 nf 2 {FET_OPTS}', 2),
            'nb_6_4':     ('mos',   f'gf180mcu::nfet_03v3 w 6.0 l 0.50 nf 4 {FET_OPTS}', 4),
            'nb_6p2_2':   ('mos',   f'gf180mcu::nfet_03v3 w 6.2 l 0.50 nf 2 {FET_OPTS}', 2),
            'nb_6p2_6':   ('mos',   f'gf180mcu::nfet_03v3 w 6.2 l 0.50 nf 6 {FET_OPTS}', 6),
            'nb_6p24_5':  ('mos',   f'gf180mcu::nfet_03v3 w 6.24 l 0.50 nf 5 {FET_OPTS}', 5),
            'nmc_4_1p5':  ('mos',   f'gf180mcu::nfet_03v3 w 4.0 l 1.50 nf 1 {FET_OPTS}', 1),
            'nmc_4p5_1p8':('mos',   f'gf180mcu::nfet_03v3 w 4.5 l 1.80 nf 1 {FET_OPTS}', 1),
            # Resistors
            'r_2p85':     ('res1', 'gf180mcu::ppolyf_u_1k w 1.0 l 2.85 guard 1 full_metal 1', 1),
            'r_3p25':     ('res1', 'gf180mcu::ppolyf_u_1k w 1.0 l 3.25 guard 1 full_metal 1', 1),
            'r_3p65':     ('res1', 'gf180mcu::ppolyf_u_1k w 1.0 l 3.65 guard 1 full_metal 1', 1),
            'r_4p5_nx2':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 4.5 nx 2 snake 0 guard 1 full_metal 1', 2),
            'r_4p75_nx3': ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 4.75 nx 3 snake 0 guard 1 full_metal 1', 3),
            'r_4p9_nx3':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 4.9 nx 3 snake 0 guard 1 full_metal 1', 3),
            'r_5p0_nx4':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.0 nx 4 snake 0 guard 1 full_metal 1', 4),
            'r_5p2_nx6':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.2 nx 6 snake 0 guard 1 full_metal 1', 6),
            'r_5p3_nx3':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.3 nx 3 snake 0 guard 1 full_metal 1', 3),
            'r_5p3_nx4':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.3 nx 4 snake 0 guard 1 full_metal 1', 4),
            'r_5p3_nx5':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.3 nx 5 snake 0 guard 1 full_metal 1', 5),
            'r_5p4_nx3':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.4 nx 3 snake 0 guard 1 full_metal 1', 3),
            'r_5p4_nx4':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.4 nx 4 snake 0 guard 1 full_metal 1', 4),
            'r_5p4_nx5':  ('resn', 'gf180mcu::ppolyf_u_1k w 1.0 l 5.4 nx 5 snake 0 guard 1 full_metal 1', 5),
            # MIM Caps (6 total!)
            'mim_62x60':  ('cap',  'gf180mcu::cap_mim_2p0fF w 6.2 l 6.0', 1),
            'mim_62x122': ('cap',  'gf180mcu::cap_mim_2p0fF w 6.2 l 12.2', 1),
        }

        cmds = ['crashbackups stop', 'load ws']
        for k, (_, gen, _) in PRIMS.items():
            cmds += [f'set c [magic::gencell_makecell {gen}]', 'load $c', f'save raw_{k}', 'load ws']
        cmds.append('quit -noprompt')
        (WORK / 'gen_raw.tcl').write_text('\n'.join(cmds) + '\n')
        run_magic(WORK, 'gen_raw.tcl')

        meta = {}
        wrap_cmds = ['crashbackups stop']
        for k, (kind, _, nf) in PRIMS.items():
            rc = parse_mag_rects(WORK / f'raw_{k}.mag')
            every = [a for v in rc.values() for a in v]
            bbox = [min(a[0] for a in every), min(a[1] for a in every),
                    max(a[2] for a in every), max(a[3] for a in every)]
            D = Draw()
            if kind in ('mos', 'mos2d'):
                dk = 'pdiffc' if k.startswith('p') else 'ndiffc'
                sd = sorted(rc[dk], key=lambda a: a[0])
                xs = [snap((a[0] + a[2]) / 2.0) for a in sd]
                ylo, yhi = min(a[1] for a in sd), max(a[3] for a in sd)
                yc = snap((ylo + yhi) / 2.0)
                pcs = sorted(rc['polycontact'], key=lambda a: a[0])
                gy = snap((pcs[0][1] + pcs[0][3]) / 2.0)
                gx = snap((pcs[0][0] + pcs[-1][2]) / 2.0)
                m1_bot = min(rc['metal1'], key=lambda a: a[1])
                m1_top = max(rc['metal1'], key=lambda a: a[3])
                yb_bot = snap((m1_bot[1] + m1_bot[3]) / 2.0)
                yb_top = snap((m1_top[1] + m1_top[3]) / 2.0)
                m1all = rc['metal1'] + rc.get('psubdiffcont', []) + rc.get('nsubdiffcont', [])
                vbars = [a for a in m1all if (a[3] - a[1]) > 0.4 * (bbox[3] - bbox[1])]
                gxl_c = snap((min(vbars, key=lambda a: a[0])[0] + min(vbars, key=lambda a: a[0])[2]) / 2.0)
                gxr_c = snap((max(vbars, key=lambda a: a[2])[0] + max(vbars, key=lambda a: a[2])[2]) / 2.0)

                if kind == 'mos2d':
                    D.rect('metal1', pcs[0][0] - 0.06, gy - 0.19, pcs[-1][2] + 0.06, gy + 0.19)
                    D.via12(gx, gy)
                    D.rect('metal1', xs[1] - 0.19, ylo, xs[1] + 0.19, yb_top + 0.19)
                    D.via12(xs[0], yc)
                    D.via12(xs[2], yc)
                    pins = {'D1': (xs[0], yc), 'G': (gx, gy), 'D2': (xs[2], yc)}
                elif nf == 1:
                    sx = snap(xs[0] - 0.34)
                    dx = snap(xs[1] + 0.34)
                    D.via12(gx, gy)
                    D.via12(xs[0], yc)
                    D.rect('metal2', sx - 0.20, yc - 0.22, xs[0] + 0.20, yc + 0.22)
                    D.via12(xs[1], yc)
                    D.rect('metal2', xs[1] - 0.20, yc - 0.22, dx + 0.20, yc + 0.22)
                    pins = {'S': (sx, yc), 'G': (gx, gy), 'D': (dx, yc)}
                else:
                    if (yhi - ylo) >= 1.42:
                        ys = snap(ylo + 0.34)
                        yd = snap(yhi - 0.34)
                    else:
                        ys = snap(ylo + 0.10)
                        yd = snap(max(yhi - 0.10, ys + 0.76))
                    D.rect('metal1', pcs[0][0] - 0.06, gy - 0.19, pcs[-1][2] + 0.06, gy + 0.19)
                    D.via12(gx, gy)
                    src_xs = xs[0::2]
                    drn_xs = xs[1::2]
                    for x in src_xs:
                        D.via12(x, ys)
                    D.rect('metal2', src_xs[0] - 0.22, ys - 0.22, src_xs[-1] + 0.22, ys + 0.22)
                    for x in drn_xs:
                        D.rect('metal1', x - 0.19, ylo, x + 0.19, yd + 0.19)
                        D.via12(x, yd)
                    D.rect('metal2', drn_xs[0] - 0.22, yd - 0.22, drn_xs[-1] + 0.22, yd + 0.22)
                    sx = src_xs[0]
                    dx = drn_xs[-1]
                    if abs(dx - gx) < 0.74:
                        dx = snap(gx + 0.76)
                        D.rect('metal2', drn_xs[0] - 0.22, yd - 0.22, dx + 0.22, yd + 0.22)
                    if abs(sx - gx) < 0.74:
                        sx = snap(gx - 0.76)
                        D.rect('metal2', sx - 0.22, ys - 0.22, src_xs[-1] + 0.22, ys + 0.22)
                    pins = {'S': (sx, ys), 'G': (gx, gy), 'D': (dx, yd)}
                wrap_cmds += [f'load raw_{k}', 'snap internal'] + D.cmds + [f'save prim_{k}']
                meta[k] = dict(kind='mos', bbox=bbox, pins=pins, yb_bot=yb_bot, yb_top=yb_top,
                               gxl_c=gxl_c, gxr_c=gxr_c)

            elif kind == 'res1':
                pcs = sorted(rc['polycontact'], key=lambda a: a[1])
                nb_x, nb_y = snap((pcs[0][0] + pcs[0][2]) / 2.0), snap((pcs[0][1] + pcs[0][3]) / 2.0)
                pt_x, pt_y = snap((pcs[-1][0] + pcs[-1][2]) / 2.0), snap((pcs[-1][1] + pcs[-1][3]) / 2.0)
                m1_bot = min(rc['metal1'], key=lambda a: a[1])
                m1_top = max(rc['metal1'], key=lambda a: a[3])
                yb_bot = snap((m1_bot[1] + m1_bot[3]) / 2.0)
                yb_top = snap((m1_top[1] + m1_top[3]) / 2.0)
                m1all = rc['metal1'] + rc.get('psubdiffcont', [])
                vbars = [a for a in m1all if (a[3] - a[1]) > 0.4 * (bbox[3] - bbox[1])]
                gxl_c = snap((min(vbars, key=lambda a: a[0])[0] + min(vbars, key=lambda a: a[0])[2]) / 2.0)
                gxr_c = snap((max(vbars, key=lambda a: a[2])[0] + max(vbars, key=lambda a: a[2])[2]) / 2.0)
                nx_p = snap(nb_x - 0.40)
                px_p = snap(pt_x + 0.40)
                D.via12(nb_x, nb_y)
                D.rect('metal2', nx_p - 0.22, nb_y - 0.22, nb_x + 0.22, nb_y + 0.22)
                D.via12(pt_x, pt_y)
                D.rect('metal2', pt_x - 0.22, pt_y - 0.22, px_p + 0.22, pt_y + 0.22)
                wrap_cmds += [f'load raw_{k}', 'snap internal'] + D.cmds + [f'save prim_{k}']
                meta[k] = dict(kind='res', bbox=bbox, pins={'N': (nx_p, nb_y), 'P': (px_p, pt_y)},
                               yb_bot=yb_bot, yb_top=yb_top, gxl_c=gxl_c, gxr_c=gxr_c)

            elif kind == 'resn':
                pcs_bot = sorted([a for a in rc['polycontact'] if a[3] < 0], key=lambda a: a[0])
                pcs_top = sorted([a for a in rc['polycontact'] if a[1] > 0], key=lambda a: a[0])
                assert len(pcs_bot) == nf and len(pcs_top) == nf
                y_bc = snap((pcs_bot[0][1] + pcs_bot[0][3]) / 2.0)
                y_tc = snap((pcs_top[0][1] + pcs_top[0][3]) / 2.0)
                m1_bot = min(rc['metal1'], key=lambda a: a[1])
                m1_top = max(rc['metal1'], key=lambda a: a[3])
                yb_bot = snap((m1_bot[1] + m1_bot[3]) / 2.0)
                yb_top = snap((m1_top[1] + m1_top[3]) / 2.0)
                m1all = rc['metal1'] + rc.get('psubdiffcont', [])
                vbars = [a for a in m1all if (a[3] - a[1]) > 0.4 * (bbox[3] - bbox[1])]
                gxl_c = snap((min(vbars, key=lambda a: a[0])[0] + min(vbars, key=lambda a: a[0])[2]) / 2.0)
                gxr_c = snap((max(vbars, key=lambda a: a[2])[0] + max(vbars, key=lambda a: a[2])[2]) / 2.0)

                x0 = snap((pcs_bot[0][0] + pcs_bot[0][2]) / 2.0)
                D.rect('metal1', pcs_bot[0][0] - 0.06, y_bc - 0.19, pcs_bot[0][2] + 0.06, y_bc + 0.19)
                D.via12(x0, y_bc)
                for i in range(nf - 1):
                    if i % 2 == 0:
                        D.rect('metal1', pcs_top[i][0] - 0.06, y_tc - 0.15, pcs_top[i + 1][2] + 0.06, y_tc + 0.15)
                    else:
                        D.rect('metal1', pcs_bot[i][0] - 0.06, y_bc - 0.15, pcs_bot[i + 1][2] + 0.06, y_bc + 0.15)
                if nf % 2 == 1:
                    xp = snap((pcs_top[-1][0] + pcs_top[-1][2]) / 2.0)
                    yp = y_tc
                    D.rect('metal1', pcs_top[-1][0] - 0.06, yp - 0.19, pcs_top[-1][2] + 0.06, yp + 0.19)
                else:
                    xp = snap((pcs_bot[-1][0] + pcs_bot[-1][2]) / 2.0)
                    yp = y_bc
                    D.rect('metal1', pcs_bot[-1][0] - 0.06, yp - 0.19, pcs_bot[-1][2] + 0.06, yp + 0.19)
                D.via12(xp, yp)
                wrap_cmds += [f'load raw_{k}', 'snap internal'] + D.cmds + [f'save prim_{k}']
                meta[k] = dict(kind='res', bbox=bbox, pins={'N': (x0, y_bc), 'P': (xp, yp)},
                               yb_bot=yb_bot, yb_top=yb_top, gxl_c=gxl_c, gxr_c=gxr_c)

            else:
                mim_r = rc.get('mimcap', []) + rc.get('mimcapcontact', [])
                mim = [min(a[0] for a in mim_r), min(a[1] for a in mim_r),
                       max(a[2] for a in mim_r), max(a[3] for a in mim_r)]
                m4 = [min(a[0] for a in rc['metal4']), min(a[1] for a in rc['metal4']),
                      max(a[2] for a in rc['metal4']), max(a[3] for a in rc['metal4'])]
                meta[k] = dict(kind='cap', bbox=bbox, mim=mim, m4=m4)

        wrap_cmds.append('quit -noprompt')
        (WORK / 'wrap_prims.tcl').write_text('\n'.join(wrap_cmds) + '\n')
        run_magic(WORK, 'wrap_prims.tcl')

        ROW0_LEFT = [
            ('XMN_B1',         'nb_3_1',     {'D':  'nb_g',   'G': 'vb1',     'S':  'VSS'}),
            ('XMN_B2',         'nb_5_1',     {'D':  'pb',     'G': 'nb_g',    'S':  'vb1'}),
            ('XN4PM',          'n_3_1',      {'D':  'lo_gp',  'G': 'mute_hi', 'S':  'VSS'}),
            ('XMN_NBSQS',      'n_2p5_1',    {'D':  'nbsq_s', 'G': 'en_l',    'S':  'nb_sq'}),
            ('XMN_SQREF',      'nb_2p5_1',   {'D':  'nb_sq',  'G': 'nb_sq',   'S':  'VSS'}),
            ('XMN_SQOFF_SQD',  'n_1_2d',     {'D1': 'nb_sq',  'G': 'enb',     'D2': 'sq_raw'}),
            ('XMN_GDIS_CMPD',  'n_1_2d',     {'D1': 'nb_g',   'G': 'enb',     'D2': 'cmp_m'}),
            ('XNOR_SQ_N1',     'n_1_1',      {'D':  'sq_b',   'G': 'sq_raw',  'S':  'VSS'}),
            ('XINV_SQ2_N',     'n_2_1',      {'D':  'mute_hi','G': 'sq_b',    'S':  'VSS'}),
            ('XMN_EN_NOR2',    'n_1_2d',     {'D1': 'en_l',   'G': 'enb',     'D2': 'sq_b'}),
            ('XMN_NBSW',       'n_4p5_1',    {'D':  'nb_sw',  'G': 'sq_b',    'S':  'nb'}),
            ('XMN_BREF',       'nb_5_1',     {'D':  'nb',     'G': 'nb',      'S':  'VSS'}),
            ('XMT1',           'nb_6_4',     {'D':  't1_d',   'G': 'nb',      'S':  'VSS'}),
            ('XMT1F',          'nb_5p25_2',  {'D':  't1_d',   'G': 'nb_sq',   'S':  'VSS'}),
            ('XMT1S',          'n_6_2',      {'D':  's1t',    'G': 'sq_b',    'S':  't1_d'}),
            ('XMT2',           'nb_6p24_5',  {'D':  't2_d',   'G': 'nb',      'S':  'VSS'}),
            ('XMT2F',          'nb_5p7_2',   {'D':  't2_d',   'G': 'nb_sq',   'S':  'VSS'}),
            ('XMT2S',          'n_6_2',      {'D':  's2t',    'G': 'sq_b',    'S':  't2_d'}),
            ('XMC_PK',         'nmc_4p5_1p8',{'D':  'VSS',    'G': 'v_pk',    'S':  'VSS'}),
            ('XMC_VBG',        'nmc_4_1p5',  {'D':  'VSS',    'G': 'vbg',     'S':  'VSS'}),
            ('XMN_VBGS',       'n_3_1',      {'D':  'vbg_s',  'G': 'en_l',    'S':  'VSS'}),
            ('XMN_GBD',        'n_1p2_1',    {'D':  'gb_d',   'G': 'gb_d',    'S':  'gb_bot'}),
            ('XMN_GBF',        'n_4p5_1',    {'D':  'gb_bot', 'G': 'sq_b',    'S':  'VSS'}),
            ('XMN_BOFF_GBDIS', 'n_1p5_2d',   {'D1': 'nb',     'G': 'mute_hi', 'D2': 'v_gbias'}),
            ('XMN_FFSUB',      'nb_1p75_1',  {'D':  'nb',     'G': 'v_ffg',   'S':  'VSS'}),
            ('XMN_FDRV',       'n_6_5',      {'D':  'vss_drv','G': 'sq_b',    'S':  'VSS'}),
        ]

        ROW1_LEFT = [
            # Co-located 3-stage CML RF Core (a1p, a1n, a2p, a2n stay 100% inside left half of Row 1!)
            ('XRL1P',          'r_3p65',     {'N':  'vdd_cml','P': 'a1p'}),
            ('XN1N',           'n_4p2_2',    {'D':  'a1p',    'G': 'in1n',    'S':  's1t'}),
            ('XN1P',           'n_4p2_2',    {'D':  'a1n',    'G': 'in1p',    'S':  's1t'}),
            ('XRL1N',          'r_3p65',     {'N':  'vdd_cml','P': 'a1n'}),
            ('XRL2P',          'r_3p25',     {'N':  'vdd_cml','P': 'a2p'}),
            ('XN2N',           'n_4p6_2',    {'D':  'a2p',    'G': 'a1n',     'S':  's2t'}),
            ('XN2P',           'n_4p6_2',    {'D':  'a2n',    'G': 'a1p',     'S':  's2t'}),
            ('XRL2N',          'r_3p25',     {'N':  'vdd_cml','P': 'a2n'}),
            ('XRL3P',          'r_2p85',     {'N':  'vdd_cml','P': 'a3p'}),
            ('XN3N',           'n_5p6_2',    {'D':  'a3p',    'G': 'a2n',     'S':  's3t'}),
            ('XN3P',           'n_5p6_2',    {'D':  'a3n',    'G': 'a2p',     'S':  's3t'}),
            ('XRL3N',          'r_2p85',     {'N':  'vdd_cml','P': 'a3n'}),
            # Envelope detector right next to in1p/in1n (146.5/148.5), VDD (152.0), and vbg (160.15)
            ('XMN_CM_CO',      'nb_2p5_2d',  {'D1': 'cmp_m',  'G': 'cmp_m',   'D2': 'sq_raw'}),
            ('XMN_PKREF_T',    'nb_1p2_2d',  {'D1': 'v_pk',   'G': 'nb_sq',   'D2': 'v_ref'}),
            ('XMN_PKREF_D',    'n_1_2d',     {'D1': 'v_pk',   'G': 'enb',     'D2': 'v_ref'}),
            ('XMN_REF',        'n_4p65_2',   {'D':  'VDD',    'G': 'vbg',     'S':  'v_ref'}),
            ('XMN_PKP',        'n_3p5_1',    {'D':  'VDD',    'G': 'in1p',    'S':  'v_pk'}),
            ('XMN_PKN',        'n_3p5_1',    {'D':  'VDD',    'G': 'in1n',    'S':  'v_pk'}),
            ('XMN_VBG_CML_D',  'n_1_2d',     {'D1': 'vdd_cml','G': 'enb',     'D2': 'vbg'}),
            # P-side Totem-Pole directly above LowerA XCOUT_P & XC3_P
            ('XRGP',           'r_4p5_nx2',  {'N':  'lo_gp',  'P': 'v_gbias'}),
            ('XNT4P',          'n_6_3',      {'D':  'vdd_drv','G': 'a3p',     'S':  'd4p'}),
            ('XNB4P',          'n_4p8_3',    {'D':  'd4p',    'G': 'g4_bot_p','S':  'vss_drv'}),
            ('XMN4DPM',        'n_2p5_1',    {'D':  'd4p',    'G': 'mute_hi', 'S':  'VSS'}),
            ('XN4NM',          'n_3_1',      {'D':  'lo_gn',  'G': 'mute_hi', 'S':  'VSS'}),
            ('XRB4N',          'r_5p0_nx4',  {'N':  'g4_bot_n','P': 'nb4'}),
        ]

        ROW2_LEFT = [
            ('XMP_NB',         'pb_4p6_4',   {'D':  'nb_sw',  'G': 'pb',      'S': 'vbh'}),
            ('XMP_GBH',        'p_5_1',      {'D':  'gb_top', 'G': 'mute_hi', 'S': 'VDD'}),
            ('XMP_CM',         'pb_5_1',     {'D':  'cmp_m',  'G': 'v_ref',   'S': 'cmp_t'}),
            ('XMP_CO',         'pb_5_1',     {'D':  'sq_raw', 'G': 'v_pk',    'S': 'cmp_t'}),
            ('XMP_CTAIL',      'pb_2p8_1',   {'D':  'cmp_t',  'G': 'pb',      'S': 'vbh'}),
            ('XMP_NBSQ',       'pb_2p5_1',   {'D':  'nbsq_s', 'G': 'pb',      'S': 'vbh'}),
            ('XMP_BREF',       'pb_5_1',     {'D':  'pb',     'G': 'pb',      'S': 'vbh'}),
            ('XMP_BOFF',       'p_1p5_1',    {'D':  'pb',     'G': 'en_l',    'S': 'VDD'}),
            ('XINV_EN_P',      'p_2_1',      {'D':  'en_l',   'G': 'enb',     'S': 'VDD'}),
            ('XNOR_SQ_P2',     'p_3_1',      {'D':  'sq_b',   'G': 'sq_raw',  'S': 'sq_pmid'}),
            ('XNOR_SQ_P1',     'p_3_1',      {'D':  'sq_pmid','G': 'enb',     'S': 'VDD'}),
            ('XINV_SQ2_P',     'p_4_1',      {'D':  'mute_hi','G': 'sq_b',    'S': 'VDD'}),
            ('XMP_BSW',        'p_6_1',      {'D':  'vbh',    'G': 'enb',     'S': 'VDD'}),
            ('XMP_NB4',        'pb_6_1',     {'D':  'nb4_s',  'G': 'pb',      'S': 'vbh'}),
            ('XMP_HCML',       'p_6_4',      {'D':  'vdd_cml','G': 'enb',     'S': 'VDD'}),
            ('XMP_HDRV',       'p_6_5',      {'D':  'vdd_drv','G': 'mute_hi', 'S': 'VDD'}),
        ]

        ROW2_MID_RES = [
            ('XRGB_H',         'r_4p75_nx3', {'N':  'gb_top',   'P': 'v_gbias'}),
            ('XRGB_L',         'r_4p9_nx3',  {'N':  'v_gbias',  'P': 'gb_d'}),
            ('XRB_D',          'r_5p3_nx3',  {'N':  'nb_g_pre', 'P': 'nb_g'}),
        ]

        ROW_RIGHT = {
            0: ('VSS', [
                ('XMT3',   'nb_6p2_6',  {'D':  't3_d',   'G': 'nb',      'S':  'VSS'}),
                ('XMT3F',  'nb_6p2_2',  {'D':  't3_d',   'G': 'nb_sq',   'S':  'VSS'}),
                ('XMT3S',  'n_6_2',     {'D':  's3t',    'G': 'sq_b',    'S':  't3_d'}),
                ('XRGN',   'r_4p5_nx2', {'N':  'lo_gn',  'P': 'v_gbias'}),
            ]),
            1: ('VSS', [
                ('XNT4N',          'n_6_3',    {'D':  'vdd_drv','G': 'a3n',     'S':  'd4n'}),
                ('XNB4N',          'n_4p8_3',  {'D':  'd4n',    'G': 'g4_bot_n','S':  'vss_drv'}),
                ('XMN4DNM',        'n_2p5_1',  {'D':  'd4n',    'G': 'mute_hi', 'S':  'VSS'}),
                ('XMN_NB4SW',      'n_3_1',    {'D':  'nb4_s',  'G': 'sq_b',    'S':  'nb4'}),
                ('XMN_NB4REF',     'n_1p6_1',  {'D':  'nb4',    'G': 'nb4',     'S':  'VSS'}),
                ('XMN_NB4O_GBDD',  'n_1_2d',   {'D1': 'nb4',    'G': 'mute_hi', 'D2': 'gb_d'}),
            ]),
            2: ('VSS', [
                ('XRVBG_MD_A', 'r_5p4_nx5', {'N': 'vbg',      'P': 'vbgm5'}),
                ('XRVBG_MD_B', 'r_5p4_nx4', {'N': 'vbgm5',    'P': 'v_ffg'}),
            ]),
        }

        ROW_SPECS = [
            (0, 360.75, 361.05, 369.55, 'VSS', 95.80,  ROW0_LEFT),
            (1, 370.35, 370.70, 379.15, 'VSS', 95.80,  ROW1_LEFT),
            (2, 380.05, 380.40, 389.15, 'VDD', 108.00, ROW2_LEFT),
        ]

        PORT_M5_X = {
            'VSS':   108.20,
            'lo_gp': 109.95,
            'lo_p':  124.35,
            'lo_n':  143.80,
            'VDD':   152.00,
            'lo_gn': 155.25,
            'enb':   174.45,
        }

        RF_TOP_NETS = {'a3p', 'a3n', 'd4p', 'd4n', 'g4_bot_p', 'g4_bot_n'}

        D = Draw()
        inst_cmds = []
        band_pins = {0: [], 1: [], 2: []}

        for r, y_bot, ym4_lo, ym4_hi, body_net, x_start, devs in ROW_SPECS:
            prev_gxr = None
            seg_min, row_yb, row_yt = None, None, 0.0
            guard_bar_xs = []
            for idx, (iname, pkey, tmap) in enumerate(devs):
                m = meta[pkey]
                cy = snap(y_bot - m['bbox'][1])
                cx = snap(x_start - m['bbox'][0]) if idx == 0 else snap(prev_gxr - m['gxl_c'])
                if idx == 0:
                    seg_min = snap(cx + m['gxl_c'])
                    row_yb = snap(cy + m['yb_bot'])
                    guard_bar_xs.append(seg_min)
                inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(cx)} {iu(cy)}', f'identify {iname}']
                for t, net in tmap.items():
                    px, py = snap(cx + m['pins'][t][0]), snap(cy + m['pins'][t][1])
                    assert not (175.45 <= px <= 177.95), f"Row {r} {iname}.{t} pin at x={px} inside [175.45..177.95] M3 keepout!"
                    band_pins[r].append((px, py, net, True))
                prev_gxr = snap(cx + m['gxr_c'])
                guard_bar_xs.append(prev_gxr)
                row_yt = max(row_yt, snap(cy + m['bbox'][3]))

            span_w = min(prev_gxr, 175.20) - seg_min
            tap_zones = [
                (seg_min, seg_min + 0.35 * span_w),
                (seg_min + 0.35 * span_w, seg_min + 0.70 * span_w),
                (seg_min + 0.70 * span_w, min(prev_gxr, 175.20)),
            ]
            taps_placed = 0
            for zlo, zhi in tap_zones:
                for cbx in guard_bar_xs:
                    if zlo <= cbx <= zhi and cbx <= 175.20 and all(abs(cbx - px) >= 0.68 for px, _, _, _ in band_pins[r]):
                        D.via12(cbx, row_yb)
                        band_pins[r].append((cbx, row_yb, body_net, True))
                        taps_placed += 1
                        break
            assert taps_placed >= 2, f"Row {r} only placed {taps_placed} guard-ring taps!"

            rbody, rdevs = ROW_RIGHT[r]
            r_prev_gxr = None
            r_guard_xs = []
            r_yb = None
            r_start_x = 178.30
            r_first_left = None
            for ridx, (riname, rpkey, rtmap) in enumerate(rdevs):
                rm = meta[rpkey]
                rcy = snap(y_bot - rm['bbox'][1])
                rcx = snap(r_start_x - rm['bbox'][0]) if ridx == 0 else snap(r_prev_gxr - rm['gxl_c'])
                if ridx == 0:
                    r_first_left = rcx + rm['bbox'][0]
                    r_yb = snap(rcy + rm['yb_bot'])
                    r_guard_xs.append(snap(rcx + rm['gxl_c']))
                inst_cmds += [f'getcell prim_{rpkey} child 0 0 parent {iu(rcx)} {iu(rcy)}', f'identify {riname}']
                for t, net in rtmap.items():
                    px, py = snap(rcx + rm['pins'][t][0]), snap(rcy + rm['pins'][t][1])
                    assert 178.10 <= px <= 198.00, (riname, t, px)
                    band_pins[r].append((px, py, net, True))
                r_prev_gxr = snap(rcx + rm['gxr_c'])
                r_guard_xs.append(r_prev_gxr)
                row_yt = max(row_yt, snap(rcy + rm['bbox'][3]))
            print(f"  Row {r}: left_end={prev_gxr:.2f}, right_span={r_first_left:.2f}..{r_prev_gxr:.2f}")
            assert prev_gxr <= 175.35, (r, prev_gxr)
            assert prev_gxr + 0.30 <= r_first_left - (1.45 if r == 2 else 0.10), (r, prev_gxr, r_first_left)
            assert r_prev_gxr <= 198.10, (r, r_prev_gxr)
            rtap_ok = False
            for rbx in reversed(r_guard_xs):
                if all(abs(rbx - px) >= 0.68 for px, _, _, _ in band_pins[r]):
                    D.via12(rbx, r_yb)
                    band_pins[r].append((rbx, r_yb, rbody, True))
                    rtap_ok = True
                    break
            assert rtap_ok, f"Row {r} right bay found no clean guard-ring tap!"
            assert row_yt <= 389.60, f"Row {r} exceeded y=389.60 ({row_yt:.2f})"

            if r == 2:
                # Separate ptap resistor island ROW2_MID_RES (>= 1.60 um right of ROW2_LEFT PMOS NWELL, <= 175.35!):
                m_prev_gxr = None
                m_start_x = snap(prev_gxr + 2.10)
                m_guard_xs = []
                m_yb = None
                for midx, (miname, mpkey, mtmap) in enumerate(ROW2_MID_RES):
                    mm = meta[mpkey]
                    mcy = snap(y_bot - mm['bbox'][1])
                    mcx = snap(m_start_x - mm['bbox'][0]) if midx == 0 else snap(m_prev_gxr - mm['gxl_c'])
                    if midx == 0:
                        m_yb = snap(mcy + mm['yb_bot'])
                        m_guard_xs.append(snap(mcx + mm['gxl_c']))
                    inst_cmds += [f'getcell prim_{mpkey} child 0 0 parent {iu(mcx)} {iu(mcy)}', f'identify {miname}']
                    for t, net in mtmap.items():
                        px, py = snap(mcx + mm['pins'][t][0]), snap(mcy + mm['pins'][t][1])
                        assert not (175.45 <= px <= 177.95), (miname, t, px)
                        band_pins[2].append((px, py, net, True))
                    m_prev_gxr = snap(mcx + mm['gxr_c'])
                    m_guard_xs.append(m_prev_gxr)
                    row_yt = max(row_yt, snap(mcy + mm['bbox'][3]))
                print(f"  Row 2 mid-res island: {m_start_x:.2f}..{m_prev_gxr:.2f}")
                assert m_prev_gxr <= 175.35, m_prev_gxr
                for mbx in m_guard_xs:
                    if all(abs(mbx - px) >= 0.68 for px, _, _, _ in band_pins[2]):
                        D.via12(mbx, m_yb)
                        band_pins[2].append((mbx, m_yb, 'VSS', True))
                        break

                lm = meta['r_5p2_nx6']
                lcx = snap(95.80 - lm['bbox'][0])
                lcy = snap(y_bot - lm['bbox'][1])
                print(f"  Row 2 far-left XRS right={lcx + lm['bbox'][2]:.2f} vs ROW2_LEFT start={x_start:.2f}")
                assert lcx + lm['bbox'][2] <= x_start - 1.45, (lcx + lm['bbox'][2], x_start)
                inst_cmds += [f'getcell prim_r_5p2_nx6 child 0 0 parent {iu(lcx)} {iu(lcy)}', 'identify XRS']
                for t, net in [('N', 'vb1'), ('P', 'VSS')]:
                    px, py = snap(lcx + lm['pins'][t][0]), snap(lcy + lm['pins'][t][1])
                    band_pins[2].append((px, py, net, True))
                lyb = snap(lcy + lm['yb_bot'])
                lbx = snap(lcx + lm['gxl_c'])
                D.via12(lbx, lyb)
                band_pins[2].append((lbx, lyb, 'VSS', True))

        # Wide-Pitch Shielded Vertical M3 -> M5 Landing Columns (100% via2/via3 disjoint from V11 fusetop!)
        LOWER_COLS = {
            'lo_p':     141.50,
            'in1p':     146.50,
            'in1n':     148.50,
            'lo_n':     150.00,
            # LowerA risers
            'g4_bot_p': 157.45,
            'lo_gp':    158.80,
            'vbg':      160.15,
            'd4p':      161.50,
            'a3n':      162.85,
            'VSS':      163.95,
            'nb4':      165.05,
            'a3p':      167.55,
            'lo_gn':    168.90,
            'd4n':      171.60,
            'nb_g_pre': 173.45,
            # LowerB risers
            'vbh':      179.30,
            'vbg_s':    180.45,
            'g4_bot_n': 181.85,
            'v_ffg':    184.35,
            'rbm10':    185.95,
        }
        col_min_y = {}
        col_max_y = {}

        def touch_col(net: str, y_val: float):
            col_min_y[net] = min(col_min_y.get(net, 360.05), snap(y_val))
            col_max_y[net] = max(col_max_y.get(net, 0.0), snap(y_val))

        X_LA_VSS = 153.50  # < 156.30, 100% outside V11 [156.30..174.70, 296.91..315.31] fusetop!

        # 1a) LowerA lower resistor bank at rcy=299.60 (all via23 placed strictly outside V11 fusetop!):
        #     XRB4P (4x5.0u: g4_bot_p <-> nb4) + XRVBG_HI_A (5x5.4u: vbgh5 <-> vbh) + XRVBG_HI_B (3x5.4u: vbgh5 <-> vbg)
        rm_4a = meta['r_5p0_nx4']
        rm_5m = meta['r_5p4_nx5']
        rm_3m = meta['r_5p4_nx3']
        rcx_l1 = snap(153.85 - rm_4a['bbox'][0])
        rcx_l2 = snap(rcx_l1 + rm_4a['gxr_c'] - rm_5m['gxl_c'])
        rcx_l3 = snap(rcx_l2 + rm_5m['gxr_c'] - rm_3m['gxl_c'])
        assert rcx_l3 + rm_3m['bbox'][2] <= 175.35, rcx_l3 + rm_3m['bbox'][2]
        rcy_la0 = 299.60
        vbgh5_pts = []
        vbg_hi_pt = None
        for iname, pkey, rcx, tmap in [
            ('XRB4P',      'r_5p0_nx4', rcx_l1, {'N': 'g4_bot_p', 'P': 'nb4'}),
            ('XRVBG_HI_A', 'r_5p4_nx5', rcx_l2, {'N': 'vbg',      'P': 'vbgh5'}),
            ('XRVBG_HI_B', 'r_5p4_nx3', rcx_l3, {'N': 'vbh',      'P': 'vbgh5'}),
        ]:
            rm = meta[pkey]
            inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(rcx)} {iu(rcy_la0)}', f'identify {iname}']
            for t, net in tmap.items():
                px, py = snap(rcx + rm['pins'][t][0]), snap(rcy_la0 + rm['pins'][t][1])
                if net == 'vbgh5':
                    vbgh5_pts.append((px, py))
                elif net == 'vbg':
                    vbg_hi_pt = (px, py)
                elif iname == 'XRB4P':
                    # Step M2 down 0.80 um to ym2=295.95 (< 296.91 fusetop and 0.36 um clear of XRVBG_HI_A.N pad!)
                    ym2 = 295.75
                    tx = LOWER_COLS[net]
                    D.rect('metal2', px - 0.22, ym2 - 0.22, px + 0.22, py + 0.22)
                    D.rect('metal2', min(px, tx) - 0.22, ym2 - 0.22, max(px, tx) + 0.22, ym2 + 0.22)
                    D.via23(tx, ym2)
                    touch_col(net, ym2)
                elif net == 'vbh':
                    # Step M2 up from y_bc (~296.75) to ym2=300.65 and route right to tx=179.30 (> 174.70 fusetop!)
                    ym2 = 300.65
                    tx = LOWER_COLS['vbh']
                    D.rect('metal2', px - 0.22, py - 0.22, px + 0.22, ym2 + 0.22)
                    D.rect('metal2', min(px, tx) - 0.22, ym2 - 0.22, max(px, tx) + 0.22, ym2 + 0.22)
                    D.via23(tx, ym2)
                    touch_col('vbh', ym2)
        assert len(vbgh5_pts) == 2 and vbg_hi_pt is not None
        # Connect vbgh5 directly across top P pins at y_tc (~302.45)
        ym_vbgh = vbgh5_pts[0][1]
        D.rect('metal2', min(p[0] for p in vbgh5_pts) - 0.22, ym_vbgh - 0.22, max(p[0] for p in vbgh5_pts) + 0.22, ym_vbgh + 0.22)
        # Route XRVBG_HI_A.N (vbg, ~161.55, 296.75) up on M2 to 301.55, left to x=152.55 (fusetop-free!), and up on M3 to 318.75
        X_VBG_CORR = 152.55
        Y_VBG_M2 = 301.55
        D.rect('metal2', vbg_hi_pt[0] - 0.22, vbg_hi_pt[1] - 0.22, vbg_hi_pt[0] + 0.22, Y_VBG_M2 + 0.22)
        D.rect('metal2', min(X_VBG_CORR, vbg_hi_pt[0]) - 0.22, Y_VBG_M2 - 0.22, max(X_VBG_CORR, vbg_hi_pt[0]) + 0.22, Y_VBG_M2 + 0.22)
        D.via23(X_VBG_CORR, Y_VBG_M2)
        D.rect('metal3', X_VBG_CORR - 0.20, Y_VBG_M2 - 0.22, X_VBG_CORR + 0.20, 318.75 + 0.22)
        D.via23(X_VBG_CORR, 318.75)
        D.rect('metal2', min(X_VBG_CORR, LOWER_COLS['vbg']) - 0.22, 318.75 - 0.22, max(X_VBG_CORR, LOWER_COLS['vbg']) + 0.22, 318.75 + 0.22)
        D.via23(LOWER_COLS['vbg'], 318.75)
        touch_col('vbg', 318.75)

        gy_la0 = snap(rcy_la0 + rm_4a['yb_bot'])
        gx_la0 = snap(rcx_l1 + rm_4a['gxr_c'])
        D.rect('metal1', X_LA_VSS - 0.19, gy_la0 - 0.19, gx_la0 + 0.19, gy_la0 + 0.19)
        D.via12(X_LA_VSS, gy_la0)
        D.via23(X_LA_VSS, gy_la0)

        # 1b) LowerA upper resistor bank at rcy=310.80 (pure M2 vertical risers to y=315.55..317.95 > 315.31 fusetop!):
        rm4 = meta['r_5p4_nx4']
        rm4b = meta['r_5p3_nx4']
        rcx_1 = snap(153.85 - rm4['bbox'][0])
        rcx_2 = snap(rcx_1 + rm4['gxr_c'] - rm4['gxl_c'])
        rcx_3 = snap(rcx_2 + rm4['gxr_c'] - rm4b['gxl_c'])
        assert rcx_3 + rm4b['bbox'][2] <= 175.35, rcx_3 + rm4b['bbox'][2]
        rcy_la = 310.80
        # Peel off M2 risers strictly bottom-to-top with zero M2 crossings:
        la_ym2_abs = {
            ('XRIN1P', 'P'): 315.55,  # vbg      (159.95 -> 160.15)
            ('XRIN1N', 'N'): 315.55,  # vbg      (161.55 -> 160.15)
            ('XRB_C',  'P'): 315.55,  # nb_g_pre (172.90 -> 173.45)
            ('XRB_C',  'N'): 316.35,  # rbm10    (168.10 -> 185.95)
            ('XRIN1N', 'P'): 317.15,  # in1n     (166.30 -> 182.90)
            ('XRIN1P', 'N'): 317.95,  # in1p     (154.95 -> 170.25)
        }
        X_IN1P_LOC = 170.25
        X_IN1N_LOC = 182.90
        vbg_la_xs = [LOWER_COLS['vbg']]
        for iname, pkey, rcx, tmap in [
            ('XRIN1P', 'r_5p4_nx4', rcx_1, {'N': 'in1p',  'P': 'vbg'}),
            ('XRIN1N', 'r_5p4_nx4', rcx_2, {'N': 'vbg',   'P': 'in1n'}),
            ('XRB_C',  'r_5p3_nx4', rcx_3, {'N': 'rbm10', 'P': 'nb_g_pre'}),
        ]:
            rm = meta[pkey]
            inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(rcx)} {iu(rcy_la)}', f'identify {iname}']
            for t, net in tmap.items():
                px, py = snap(rcx + rm['pins'][t][0]), snap(rcy_la + rm['pins'][t][1])
                ym2 = la_ym2_abs[(iname, t)]
                D.rect('metal2', px - 0.22, py - 0.22, px + 0.22, ym2 + 0.22)
                if net == 'vbg':
                    vbg_la_xs.append(px)
                elif net == 'in1p':
                    D.rect('metal2', min(px, X_IN1P_LOC) - 0.22, ym2 - 0.22, max(px, X_IN1P_LOC) + 0.22, ym2 + 0.22)
                    D.via23(X_IN1P_LOC, ym2)
                elif net == 'in1n':
                    D.rect('metal2', min(px, X_IN1N_LOC) - 0.22, ym2 - 0.22, max(px, X_IN1N_LOC) + 0.22, ym2 + 0.22)
                    D.via23(X_IN1N_LOC, ym2)
                else:
                    tx = LOWER_COLS[net]
                    D.rect('metal2', min(px, tx) - 0.22, ym2 - 0.22, max(px, tx) + 0.22, ym2 + 0.22)
                    D.via23(tx, ym2)
                    touch_col(net, ym2)
        D.rect('metal2', min(vbg_la_xs) - 0.22, 315.55 - 0.22, max(vbg_la_xs) + 0.22, 315.55 + 0.22)
        D.via23(LOWER_COLS['vbg'], 315.55)
        touch_col('vbg', 315.55)

        gy_la = snap(rcy_la + rm4['yb_bot'])
        gx_la = snap(rcx_1 + rm4['gxr_c'])
        D.rect('metal1', X_LA_VSS - 0.19, gy_la - 0.19, gx_la + 0.19, gy_la + 0.19)
        D.via12(X_LA_VSS, gy_la)
        D.via23(X_LA_VSS, gy_la)

        def place_lower_cap(cname: str, ckey: str, cx: float, cy: float, top_net: str, bot_net: str,
                            x_top_override=None, x_bot_override=None):
            cm = meta[ckey]
            m4b = snap(cy + cm['m4'][1])
            mim_l, mim_r = snap(cx + cm['mim'][0]), snap(cx + cm['mim'][2])
            m4_l, m4_r = snap(cx + cm['m4'][0]), snap(cx + cm['m4'][2])
            y_tab = snap(m4b - 1.45)
            inst_cmds.extend([f'getcell raw_{ckey} child 0 0 parent {iu(cx)} {iu(cy)}', f'identify {cname}'])

            xt = x_top_override if x_top_override is not None else LOWER_COLS[top_net]
            xb = x_bot_override if x_bot_override is not None else LOWER_COLS[bot_net]
            assert mim_l + 0.18 <= xt <= mim_r - 0.18, (cname, 'TOP', xt, mim_l, mim_r)
            assert m4_l + 0.25 <= xb <= m4_r - 0.25, (cname, 'BOT', xb, m4_l, m4_r)
            assert abs(xt - xb) >= 2.20, (cname, xt, xb)
            for x_chk, n_chk in [(xt, top_net), (xb, bot_net)]:
                for cn, cx_col in LOWER_COLS.items():
                    if cn != n_chk and not (cn == 'rbm10' and y_tab > 330.0):
                        assert abs(x_chk - cx_col) >= 0.72, (cname, n_chk, x_chk, cn, cx_col)

            D.rect('metal5', xt - 0.30, y_tab - 0.25, xt + 0.30, m4b + 1.80)
            D.via45(xt, y_tab)
            D.via34(xt, y_tab)
            D.rect('metal4', xb - 0.24, y_tab - 0.20, xb + 0.24, m4b + 0.20)
            D.rect('metal4', max(xb - 0.45, m4_l), m4b - 0.15, min(xb + 0.45, m4_r), m4b + 0.05)
            D.via34(xb, y_tab)
            return xt, xb, y_tab

        # 2) LowerA 4 MIM caps (XCOUT_P & XCOUT_N at cy=326.80; XC3_P & XCIN_P at cy=342.80, well below 351.05 chip-top M5!):
        for cname, ckey, cx, cy, tnet, bnet, xt_loc, xb_loc, ym2_t, ym2_b in [
            ('XCOUT_P', 'mim_62x122', 160.15, 326.80, 'lo_gp',    'd4p',  158.80, 161.50, None,   None),
            ('XCOUT_N', 'mim_62x122', 170.35, 326.80, 'lo_gn',    'd4n',  168.90, 171.60, None,   None),
            ('XC3_P',   'mim_62x60',  160.15, 342.80, 'g4_bot_p', 'a3n',  157.45, 162.85, None,   None),
            ('XCIN_P',  'mim_62x60',  170.35, 342.80, 'in1p',     'lo_p', 170.25, 172.52, 346.25, 347.00),
        ]:
            xt, xb, yt = place_lower_cap(cname, ckey, cx, cy, tnet, bnet, x_top_override=xt_loc, x_bot_override=xb_loc)
            if ym2_t is None:
                touch_col(tnet, yt)
            else:
                y_m3_lo = 317.95 if cname == 'XCIN_P' else min(yt, ym2_t)
                D.rect('metal3', xt - 0.20, y_m3_lo - 0.22, xt + 0.20, max(yt, ym2_t) + 0.22)
                D.via23(xt, ym2_t)
                D.rect('metal2', min(LOWER_COLS[tnet], xt) - 0.22, ym2_t - 0.22, max(LOWER_COLS[tnet], xt) + 0.22, ym2_t + 0.22)
                D.via23(LOWER_COLS[tnet], ym2_t)
                touch_col(tnet, ym2_t)

            if ym2_b is None:
                touch_col(bnet, yt)
            else:
                D.rect('metal3', xb - 0.20, min(yt, ym2_b) - 0.22, xb + 0.20, max(yt, ym2_b) + 0.22)
                D.via23(xb, ym2_b)
                D.rect('metal2', min(LOWER_COLS[bnet], xb) - 0.22, ym2_b - 0.22, max(LOWER_COLS[bnet], xb) + 0.22, ym2_b + 0.22)
                D.via23(LOWER_COLS[bnet], ym2_b)
                touch_col(bnet, ym2_b)

        # 3) LowerB 5 abutted poly resistor banks at cx=182.70 (starting y=287.10 -> top y ~ 328.4, M1/M2/M3 clear in 178..187 above y=285!):
        #    Wait: check V11 M2 in 178..187 at y=288..293.5! Start at y=294.20 with 4 resistors (XRVBG_LO1 nx5, XRVBG_LO2 nx4, XRB_A nx5, XRB_B nx5)
        #    and place XRB4N (nx4: g4_bot_n <-> nb4) in LowerA at rcy=290.20? NO — V11 M2 is at 288..293.5!
        #    Instead, place XRB4N right in ROW2_RIGHT (which only used 16.8u out of 19.8u? Or cx=191.50 in Row 2? ROW_RIGHT goes to 198.0, and Row 0 right only used 16.5u out of 19.8u!).
        #    Wait: let's check LowerB 5-resistor stack starting at 294.20: 4 resistors was 294.75..328.57 = 33.82 um (8.45 um/resistor); 5 resistors would be 294.20..336.4, overlapping cy=334.10.
        #    Keep LowerB at 4 resistors (294.75..328.50) and put XRB4N at cx=192.50 in LowerC (x=191.60..197.80? No, V11 M3 is at 188..197 below 359!).
        #    Even better: put XRB4N right in ROW2_LEFT (which only used 64u out of 68.7u? Let's check: ROW2_LEFT has 67.7u available from 107.40..175.10, or move XRGB_L (5.2u) to ROW0_RIGHT and XRB4N (6.6u) to ROW2_LEFT!).
        X_LB_VSS = 178.48
        lb_gy_min = 999.0
        lb_mid_pts = collections.defaultdict(list)
        prev_lb_top = None
        for iname, pkey, tmap in [
            ('XRVBG_LO1', 'r_5p4_nx5', {'N': 'v_ffg', 'P': 'vbgl5'}),
            ('XRVBG_LO2', 'r_5p4_nx4', {'N': 'vbg_s', 'P': 'vbgl5'}),
            ('XRB_A',     'r_5p3_nx5', {'N': 'vbh',   'P': 'rbm5'}),
            ('XRB_B',     'r_5p3_nx5', {'N': 'rbm5',  'P': 'rbm10'}),
        ]:
            rm = meta[pkey]
            rcx_b = 182.70
            rcy = snap(294.75 - rm['bbox'][1]) if prev_lb_top is None else snap(prev_lb_top - rm['yb_bot'])
            prev_lb_top = snap(rcy + rm['yb_top'])
            inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(rcx_b)} {iu(rcy)}', f'identify {iname}']
            gy_i = snap(rcy + rm['yb_bot'])
            lb_gy_min = min(lb_gy_min, gy_i)
            gx_l = snap(rcx_b + rm['gxl_c'])
            D.rect('metal1', min(X_LB_VSS, gx_l) - 0.19, gy_i - 0.19, max(X_LB_VSS, gx_l) + 0.19, gy_i + 0.19)
            D.via12(X_LB_VSS, gy_i)
            D.via23(X_LB_VSS, gy_i)
            for t, net in tmap.items():
                px, py = snap(rcx_b + rm['pins'][t][0]), snap(rcy + rm['pins'][t][1])
                if net in LOWER_COLS:
                    tx = LOWER_COLS[net]
                    D.rect('metal2', min(px, tx) - 0.22, py - 0.22, max(px, tx) + 0.22, py + 0.22)
                    D.via23(tx, py)
                    touch_col(net, py)
                else:
                    lb_mid_pts[net].append((px, py))
        print(f"  LowerB 4-resistor stack y-span: {lb_gy_min:.2f} .. {prev_lb_top:.2f}")

        for mnet, pts in sorted(lb_mid_pts.items()):
            assert len(pts) == 2, (mnet, pts)
            xm_j = 186.75
            ys_j = []
            for px, py in pts:
                D.rect('metal2', min(px, xm_j) - 0.22, py - 0.22, max(px, xm_j) + 0.22, py + 0.22)
                ys_j.append(py)
            D.rect('metal2', xm_j - 0.22, min(ys_j) - 0.22, xm_j + 0.22, max(ys_j) + 0.22)

        # 4) LowerB 2 MIM caps at cx=182.70 (XCIN_N at cy=334.10, XC3_N at cy=345.10 -> top M4 = 348.70 < 351.05 chip-top M5!):
        #    Route in1n & lo_n through fusetop-free M3 corridor x=152.55 & x=153.55 up to y=347.75 & y=348.50 (> 341.61 fusetop!)
        for cname, ckey, cy_val, tnet, bnet, xt_loc, xb_loc, ym2_t, ym2_b in [
            ('XCIN_N', 'mim_62x60', 334.10, 'in1n',     'lo_n', 182.90, 185.15, None, None),
            ('XC3_N',  'mim_62x60', 345.10, 'g4_bot_n', 'a3p',  181.85, 185.15, None, 338.80),
        ]:
            xt, xb, yt = place_lower_cap(cname, ckey, 182.70, cy_val, tnet, bnet, x_top_override=xt_loc, x_bot_override=xb_loc)
            if cname == 'XCIN_N':
                # Top plate (in1n, xt=182.90): join XRIN1N.P at 317.15 up through yt=329.05 to 338.05 -> M3 corridor x=152.55 -> 347.75 -> 148.50
                D.rect('metal3', xt - 0.20, 317.15 - 0.22, xt + 0.20, 338.05 + 0.22)
                D.via23(xt, 338.05)
                D.rect('metal2', 152.55 - 0.22, 338.05 - 0.22, xt + 0.22, 338.05 + 0.22)
                D.via23(152.55, 338.05)
                D.rect('metal3', 152.55 - 0.20, 338.05 - 0.22, 152.55 + 0.20, 347.75 + 0.22)
                D.via23(152.55, 347.75)
                D.rect('metal2', LOWER_COLS['in1n'] - 0.22, 347.75 - 0.22, 152.55 + 0.22, 347.75 + 0.22)
                D.via23(LOWER_COLS['in1n'], 347.75)
                touch_col('in1n', 347.75)

                # Bot plate (lo_n, xb=185.15): yt=329.05 -> 329.85 -> M3 corridor x=153.55 -> 348.50 -> 150.00
                D.rect('metal3', xb - 0.20, yt - 0.22, xb + 0.20, 329.85 + 0.22)
                D.via23(xb, 329.85)
                D.rect('metal2', 153.55 - 0.22, 329.85 - 0.22, xb + 0.22, 329.85 + 0.22)
                D.via23(153.55, 329.85)
                D.rect('metal3', 153.55 - 0.20, 329.85 - 0.22, 153.55 + 0.20, 348.50 + 0.22)
                D.via23(153.55, 348.50)
                D.rect('metal2', LOWER_COLS['lo_n'] - 0.22, 348.50 - 0.22, 153.55 + 0.22, 348.50 + 0.22)
                D.via23(LOWER_COLS['lo_n'], 348.50)
                touch_col('lo_n', 348.50)
                continue

            if ym2_t is None:
                touch_col(tnet, yt)
            else:
                D.rect('metal3', xt - 0.20, min(yt, ym2_t) - 0.22, xt + 0.20, max(yt, ym2_t) + 0.22)
                D.via23(xt, ym2_t)
                D.rect('metal2', min(LOWER_COLS[tnet], xt) - 0.22, ym2_t - 0.22, max(LOWER_COLS[tnet], xt) + 0.22, ym2_t + 0.22)
                D.via23(LOWER_COLS[tnet], ym2_t)
                touch_col(tnet, ym2_t)

            if ym2_b is None:
                tx_la = LOWER_COLS[bnet]
                D.via23(xb, yt)
                D.rect('metal2', tx_la - 0.22, yt - 0.22, xb + 0.22, yt + 0.22)
                D.via23(tx_la, yt)
                touch_col(bnet, yt)
            else:
                D.rect('metal3', xb - 0.20, min(yt, ym2_b) - 0.22, xb + 0.20, max(yt, ym2_b) + 0.22)
                D.via23(xb, ym2_b)
                D.rect('metal2', min(LOWER_COLS[bnet], xb) - 0.22, ym2_b - 0.22, max(LOWER_COLS[bnet], xb) + 0.22, ym2_b + 0.22)
                D.via23(LOWER_COLS[bnet], ym2_b)
                touch_col(bnet, ym2_b)

        Y_VSS_BRIDGE = 328.90
        D.rect('metal3', X_LA_VSS - 0.20, gy_la0 - 0.22, X_LA_VSS + 0.20, Y_VSS_BRIDGE + 0.22)
        D.via23(X_LA_VSS, Y_VSS_BRIDGE)
        D.rect('metal3', X_LB_VSS - 0.20, lb_gy_min - 0.22, X_LB_VSS + 0.20, Y_VSS_BRIDGE + 0.22)
        D.via23(X_LB_VSS, Y_VSS_BRIDGE)
        D.rect('metal2', X_LA_VSS - 0.22, Y_VSS_BRIDGE - 0.22, X_LB_VSS + 0.22, Y_VSS_BRIDGE + 0.22)
        D.via23(LOWER_COLS['VSS'], Y_VSS_BRIDGE)
        touch_col('VSS', Y_VSS_BRIDGE)

        Y_LAND = 360.05
        m5_xs_for_net = collections.defaultdict(list)
        m5_y_spans = collections.defaultdict(list)
        used_m5_x = []

        for net, x0 in PORT_M5_X.items():
            m5_xs_for_net[net].append(x0)
            m5_y_spans[(net, x0)].append(Y_LAND)
            used_m5_x.append(x0)

        for net, xcol in LOWER_COLS.items():
            assert net in col_min_y, f"Unused LOWER_COL {net}"
            assert not (175.45 <= xcol <= 177.95), xcol
            ylo_m3 = col_min_y[net]
            if net == 'rbm10':
                yhi_m3 = col_max_y[net]
                D.rect('metal3', xcol - 0.20, ylo_m3 - 0.22, xcol + 0.20, yhi_m3 + 0.22)
                continue
            D.rect('metal3', xcol - 0.20, ylo_m3 - 0.22, xcol + 0.20, Y_LAND + 0.22)
            D.via34(xcol, Y_LAND)
            D.via45(xcol, Y_LAND)
            m5_xs_for_net[net].append(xcol)
            m5_y_spans[(net, xcol)].append(Y_LAND)
            used_m5_x.append(xcol)

        # Right-bay VSS M5 stitch column (186.92 <= 187.40 clear of chip-top M5 at 188.19; no close-in M5 shields on lo_gp/lo_gn to minimize parasitic C!)
        for x_sh in (186.92,):
            m5_xs_for_net['VSS'].append(x_sh)
            used_m5_x.append(x_sh)

        used_rf_m5_x = [LOWER_COLS['g4_bot_p'], LOWER_COLS['g4_bot_n'], LOWER_COLS['a3p'], LOWER_COLS['a3n']]

        def alloc_m5_near(target: float, is_rf: bool = False) -> float:
            for k in range(350):
                for sgn in (1, -1):
                    cand = snap(target + sgn * k * 0.20)
                    if (96.2 <= cand <= 186.8 and not (175.20 <= cand <= 178.20)
                            and all(abs(cand - ux) >= 1.02 for ux in used_m5_x)
                            and (not is_rf or all(abs(cand - rx) >= 2.20 for rx in used_rf_m5_x))):
                        used_m5_x.append(cand)
                        if is_rf:
                            used_rf_m5_x.append(cand)
                        return cand
            raise AssertionError(f"No M5 column available near {target} (is_rf={is_rf})")

        nets_in_rows = collections.defaultdict(set)
        for r in (0, 1, 2):
            for _, _, net, _ in band_pins[r]:
                nets_in_rows[net].add(r)

        cand_m5_reqs = []
        for net, rset in sorted(nets_in_rows.items()):
            if net in m5_xs_for_net:
                continue
            if len(rset) >= 2:
                all_xs = [px for r in rset for px, _, n, _ in band_pins[r] if n == net]
                target = snap(min(186.5, sum(all_xs) / len(all_xs)))
                cand_m5_reqs.append((target, net))
        for target, net in sorted(cand_m5_reqs, key=lambda t: (-t[0], t[1])):
            best_x = alloc_m5_near(target)
            m5_xs_for_net[net].append(best_x)

        min_m5_gap = min(abs(a - b) for i, a in enumerate(used_m5_x) for b in used_m5_x[i + 1:])
        print(f"  Assigned {len(used_m5_x)} vertical M5 columns across {len(m5_xs_for_net)} nets (min M5 center pitch={min_m5_gap:.2f} um)")
        assert min_m5_gap >= 1.00, sorted(used_m5_x)

        for net, xlist in m5_xs_for_net.items():
            assert len(nets_in_rows[net]) >= 1 or net in ('lo_p', 'lo_n'), f"Net {net} has M5 anchor(s) {xlist} but appears in zero active rows!"

        for r, y_bot, ym4_lo, ym4_hi, body_net, _, devs in ROW_SPECS:
            by_net = collections.defaultdict(list)
            for px, py, net, v23 in band_pins[r]:
                by_net[net].append((px, py, v23))
            if r == 0:
                by_net.setdefault('lo_p', [])
                by_net.setdefault('lo_n', [])

            seg_items = []
            for net, pts in by_net.items():
                m5s = m5_xs_for_net.get(net, [])
                if r == 1 and net in ('lo_gp', 'lo_gn'):
                    m5s = [LOWER_COLS[net]]
                if net == 'VSS' and r in (0, 1):
                    pts_l = [p for p in pts if p[0] < 176.0]
                    pts_r = [p for p in pts if p[0] > 176.0]
                    if pts_l:
                        seg_items.append((net, pts_l, [x for x in m5s if x < 176.0]))
                    if pts_r:
                        seg_items.append((f'{net}__R', pts_r, [x for x in m5s if x > 176.0]))
                elif net == 'VSS' and r == 2:
                    pts_l = [p for p in pts if p[0] < 115.0]
                    pts_m = [p for p in pts if 115.0 <= p[0] < 176.0]
                    pts_r = [p for p in pts if p[0] > 176.0]
                    if pts_l:
                        seg_items.append((f'{net}__L', pts_l, [x for x in m5s if x < 115.0]))
                    m5_mid = [x for x in m5s if 140.0 <= x <= 170.0]
                    if m5_mid or pts_m:
                        seg_items.append((f'{net}__SHLD', pts_m, m5_mid))
                    if pts_r:
                        seg_items.append((f'{net}__R', pts_r, [x for x in m5s if x > 176.0]))
                else:
                    seg_items.append((net, pts, m5s))

            ivs_main = []
            seg_map = {}
            for skey, pts, m5s in seg_items:
                xs = [p[0] for p in pts] + list(m5s)
                if not xs:
                    continue
                xlo, xhi = min(xs) - 0.24, max(xs) + 0.24
                if xhi - xlo < 0.90:
                    mid = snap((xlo + xhi) / 2.0)
                    xlo, xhi = mid - 0.45, mid + 0.45
                if xlo < 95.85:
                    xlo, xhi = 95.85, max(xhi, 96.75)
                if xhi > 198.05:
                    xhi, xlo = 198.05, min(xlo, 197.15)
                base_net = skey.split('__')[0]
                ivs_main.append((xlo, xhi, skey))
                seg_map[skey] = (base_net, pts, m5s)

            tracks = []
            net_trk = {}
            for xlo, xhi, skey in sorted(ivs_main):
                ti = 0
                while ti < len(tracks) and tracks[ti] + 0.55 >= xlo:
                    ti += 1
                if ti == len(tracks):
                    tracks.append(xhi)
                else:
                    tracks[ti] = xhi
                net_trk[skey] = (ti, xlo, xhi)

            pitch = snap(min(0.85, (ym4_hi - ym4_lo) / max(len(tracks) - 1, 1)))
            assert pitch >= 0.65, (
                f"Row {r} needed {len(tracks)} M4 tracks (pitch={pitch} < 0.65)!\n"
                f"  SEGS: {[(s, round(a,2), round(b,2)) for a,b,s in sorted(ivs_main)]}"
            )
            max_y = ym4_lo + (len(tracks) - 1) * pitch
            print(f"  Row {r}: packed {len(seg_map)} segments into {len(tracks)} M4 tracks at pitch={pitch:.3f} um (y={ym4_lo:.2f}..{max_y:.2f} <= {ym4_hi:.2f})")

            for skey, (net, pts, m5s) in seg_map.items():
                ti, xlo, xhi = net_trk[skey]
                ym4 = snap(ym4_lo + (len(tracks) - 1 - ti) * pitch) if r == 1 else snap(ym4_lo + ti * pitch)
                D.rect('metal4', xlo, ym4 - 0.18, xhi, ym4 + 0.18)
                for xm5 in m5s:
                    D.via45(xm5, ym4)
                    m5_y_spans[(net, xm5)].append(ym4)
                by_x = collections.defaultdict(list)
                for px, py, v23 in pts:
                    by_x[px].append((py, v23))
                for px, pylist in by_x.items():
                    ys = [ym4] + [py for py, _ in pylist]
                    ylo, yhi = min(ys) - 0.22, max(ys) + 0.22
                    if yhi - ylo < 0.80:
                        mid = snap((ylo + yhi) / 2.0)
                        ylo, yhi = mid - 0.40, mid + 0.40
                    D.rect('metal3', px - 0.20, ylo, px + 0.20, yhi)
                    D.via34(px, ym4)
                    for py, v23 in pylist:
                        if v23:
                            D.via23(px, py)

        label_cmds = []
        for (net, xm5), ys in m5_y_spans.items():
            ylo, yhi = min(ys) - 0.30, max(ys) + 0.30
            if yhi - ylo < 1.30:
                mid = snap((ylo + yhi) / 2.0)
                ylo, yhi = mid - 0.65, mid + 0.65
            assert ylo >= 359.70, f"M5 stitch column ({net}, {xm5}) dropped below y=359.70 ({ylo})!"
            D.rect('metal5', xm5 - 0.25, ylo, xm5 + 0.25, yhi)
            if PORT_M5_X.get(net) == xm5:
                ymid = snap((ylo + yhi) / 2.0)
                label_cmds += [
                    f'box values {iu(xm5 - 0.10)} {iu(ymid - 0.10)} {iu(xm5 + 0.10)} {iu(ymid + 0.10)}',
                    f'label {net} FreeSans 5 0 0 0 c metal5',
                    'port make',
                ]

        build_tcl = ['crashbackups stop', 'load pt_rxmix_lorst_hier', 'snap internal']
        build_tcl += inst_cmds + D.cmds + [
            'flatten pt_rxmix_lorst',
            'load pt_rxmix_lorst',
            'snap internal',
        ] + label_cmds + [
            'select top cell',
            'drc euclidean on', 'drc style drc(full)', 'drc check', 'drc catchup',
            'puts "LORST_V14_MAGIC_DRC: [drc list count total]"',
            'set drcres2 [drc listall why]',
            'foreach {err coords} $drcres2 { puts "  FLAT_ERR: $err ([llength $coords]) -> [lindex $coords 0]" }',
            'save pt_rxmix_lorst',
            'cif ostyle gdsii',
            'gds write /work/pt_rxmix_lorst_v14.gds',
            'extract do local', 'extract all',
            'ext2spice lvs', 'ext2spice subcircuit top on',
            'ext2spice -o /work/lorst_extracted.spice',
            'quit -noprompt',
        ]
        (WORK / 'build_lorst.tcl').write_text('\n'.join(build_tcl) + '\n')
        out_log = run_magic(WORK, 'build_lorst.tcl')
        for line in out_log.splitlines():
            if 'LORST_V14_' in line or 'FLAT_ERR:' in line:
                print(line)
        assert 'LORST_V14_MAGIC_DRC: 0' in out_log, "Standalone Magic 8.3.678 DRC failed!"

        shutil.copy2(WORK / 'pt_rxmix_lorst_v14.gds', GDS_DIR / 'pt_rxmix_lorst_v14.gds')

        setup = str(HOST_PDK / 'libs.tech/netgen/gf180mcuD_setup.tcl')
        subprocess.run(
            [NETGEN_BIN, '-batch', 'lvs',
             f'{WORK}/lorst_extracted.spice pt_rxmix_lorst',
             f'{WORK}/lorst_ref.spice pt_rxmix_lorst',
             setup, f'{WORK}/netgen_lvs.txt'],
            capture_output=True, text=True, check=False,
        )
        lvs_txt = (WORK / 'netgen_lvs.txt').read_text()
        final_line = lvs_txt[lvs_txt.rfind('Final result:'):].splitlines()[0] if 'Final result:' in lvs_txt else lvs_txt[-800:]
        print("Standalone Netgen LVS:", final_line)
        if 'Circuits match uniquely.' not in lvs_txt:
            print(lvs_txt[:4000])
            print('---')
            print(lvs_txt[-3000:])
        assert 'Circuits match uniquely.' in lvs_txt

        for deck_name, deck_sw in [('main', 'all,-antenna,-density,-cup'), ('antenna', 'antenna')]:
            rep = WORK / f'kl_{deck_name}.lyrdb'
            p_kl = subprocess.run([
                KLAYOUT_BIN, '-b',
                '-r', str(HOST_PDK / 'libs.tech/klayout/tech/drc/gf180mcu.drc'),
                '-rd', f'input={GDS_DIR}/pt_rxmix_lorst_v14.gds',
                '-rd', 'topcell=pt_rxmix_lorst',
                '-rd', f'report={rep}',
                '-rd', f'decks={deck_sw}',
                '-rd', 'variant=gf180mcuD',
                '-rd', 'workers=1', '-rd', 'threads=2',
            ], capture_output=True, text=True)
            cnt = collections.Counter()
            if rep.exists():
                for _, el in ET.iterparse(rep):
                    if el.tag == 'item':
                        cat = (el.findtext('category') or '').strip("'").split(':')[0].strip("' ")
                        cnt[cat] += 1
                        el.clear()
            print(f"Standalone KLayout DRC ({deck_name}): exit={p_kl.returncode}, total={sum(cnt.values())}, rules={dict(cnt)}")
            assert sum(cnt.values()) == 0, cnt

        print(f"SUCCESS: Wrote {GDS_DIR / 'pt_rxmix_lorst_v14.gds'} and {SPICE_DIR / 'pt_rxmix_lorst_v14.spice'}")
    finally:
        work_ctx.cleanup()


if __name__ == '__main__':
    main()
