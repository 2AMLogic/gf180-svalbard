#!/usr/bin/env python3
"""Correct-by-construction 3-row M3(intra-row V) + M4(intra-row H) + M5(cross-row V) builder
for high-bandwidth standalone pt_rxmix_lorst.gds (R=1.2k CML loads, 24u/0.28u CML pairs, 8.5x8.5 MIM AC offset cancel,
24u/72u dual 5T active-mirror CML-to-CMOS, 24/7.5 -> 24/12 -> 48/24 tapered CMOS drivers),
with Magic DRC + KLayout DRC (main + antenna) + Netgen LVS!"""
import collections, json, math, os, re, shutil, subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import os as _os; SCRATCH = Path(_os.environ.get('V12_RF_SCRATCH', '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/v12-rf-RZRl9v'))
PDK = Path('/Users/rwalters/pdks/pdk-root/gf180mcuD')
WORK = SCRATCH / 'lorst_build'
if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)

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

def run_magic(tcl_name: str):
    cmd = [
        'docker', 'run', '--rm', '--network', 'none',
        '-e', 'OMP_NUM_THREADS=1', '-e', 'PDK_ROOT=/pdk_compat', '-e', 'PDK=gf180mcuD',
        '-v', f'{SCRATCH / "pdk_compat"}:/pdk_compat:ro',
        '-v', f'{WORK}:/work', '-w', '/work',
        'magic-arm64:local', 'sh', '-c',
        f'magic -dnull -noconsole -rcfile /pdk_compat/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc /work/{tcl_name}'
    ]
    p = subprocess.run(cmd, capture_output=True, text=True)
    (WORK / f'{tcl_name}.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    return p.stdout + p.stderr

SPICE_REF = """* pt_rxmix_lorst high-bandwidth schematic (R=1.2k CML, 8.5x8.5 MIM AC offset cancel, dual 5T + CMOS driver)
.subckt pt_rxmix_lorst lo_p lo_n lo_gp lo_gn enb VDD VSS
XINV_P en_l enb VDD VDD pfet_03v3 w=2u l=0.28u
XINV_N en_l enb VSS VSS nfet_03v3 w=1u l=0.28u

XBP_0 vbt enb VDD VDD pfet_03v3 w=6u l=0.28u
XBP_1 vbt enb VDD VDD pfet_03v3 w=6u l=0.28u
XBP_2 vbt enb VDD VDD pfet_03v3 w=6u l=0.28u
XBP_3 vbt enb VDD VDD pfet_03v3 w=6u l=0.28u
XRB_0 vbt rb1 VSS ppolyf_u_1k r_width=1u r_length=4.2u
XRB_1 rb1 nb  VSS ppolyf_u_1k r_width=1u r_length=4.2u
XMB nb nb VSS VSS nfet_03v3 w=6u l=0.5u
XMN_NB nb enb VSS VSS nfet_03v3 w=2u l=0.28u

XHP_0  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_1  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_2  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_3  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_4  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_5  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_6  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_7  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_8  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_9  vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_10 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_11 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_12 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_13 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_14 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u
XHP_15 vhc enb VDD VDD pfet_03v3 w=6u l=0.28u

XM1T_0 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_1 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_2 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_3 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_4 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_5 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_6 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_7 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_8 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1T_9 s1t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM1P_0 s1n lo_p s1t VSS nfet_03v3 w=6u l=0.28u
XM1P_1 s1n lo_p s1t VSS nfet_03v3 w=6u l=0.28u
XM1P_2 s1n lo_p s1t VSS nfet_03v3 w=6u l=0.28u
XM1P_3 s1n lo_p s1t VSS nfet_03v3 w=6u l=0.28u
XM1N_0 s1p lo_n s1t VSS nfet_03v3 w=6u l=0.28u
XM1N_1 s1p lo_n s1t VSS nfet_03v3 w=6u l=0.28u
XM1N_2 s1p lo_n s1t VSS nfet_03v3 w=6u l=0.28u
XM1N_3 s1p lo_n s1t VSS nfet_03v3 w=6u l=0.28u
XR1P vhc s1n VSS ppolyf_u_1k r_width=1.5u r_length=1.32u
XR1N vhc s1p VSS ppolyf_u_1k r_width=1.5u r_length=1.32u

XRV1 vbt vcm_lo VSS ppolyf_u_1k r_width=1u r_length=4.5u
XRV2_0 vcm_lo rv2m VSS ppolyf_u_1k r_width=1u r_length=4.5u
XRV2_1 rv2m vcm_b VSS ppolyf_u_1k r_width=1u r_length=4.5u
XMN_VB vcm_b en_l VSS VSS nfet_03v3 w=4u l=0.28u
XCAP_P a2p s1p cap_mim_2f0_m4m5_noshield c_width=7u c_length=9.5u
XCAP_N a2n s1n cap_mim_2f0_m4m5_noshield c_width=7u c_length=9.5u
XRAC_P a2p vcm_lo VSS ppolyf_u_1k r_width=1u r_length=4.5u
XRAC_N a2n vcm_lo VSS ppolyf_u_1k r_width=1u r_length=4.5u

XM2T_0 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_1 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_2 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_3 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_4 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_5 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_6 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_7 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_8 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2T_9 s2t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM2P_0 s2n a2p s2t VSS nfet_03v3 w=6u l=0.28u
XM2P_1 s2n a2p s2t VSS nfet_03v3 w=6u l=0.28u
XM2P_2 s2n a2p s2t VSS nfet_03v3 w=6u l=0.28u
XM2P_3 s2n a2p s2t VSS nfet_03v3 w=6u l=0.28u
XM2N_0 s2p a2n s2t VSS nfet_03v3 w=6u l=0.28u
XM2N_1 s2p a2n s2t VSS nfet_03v3 w=6u l=0.28u
XM2N_2 s2p a2n s2t VSS nfet_03v3 w=6u l=0.28u
XM2N_3 s2p a2n s2t VSS nfet_03v3 w=6u l=0.28u
XR2P vhc s2n VSS ppolyf_u_1k r_width=1.5u r_length=1.32u
XR2N vhc s2p VSS ppolyf_u_1k r_width=1.5u r_length=1.32u

XM3T_0 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_1 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_2 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_3 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_4 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_5 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_6 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_7 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_8 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3T_9 s3t nb VSS VSS nfet_03v3 w=6u l=0.5u
XM3P_0 s3n s2p s3t VSS nfet_03v3 w=6u l=0.28u
XM3P_1 s3n s2p s3t VSS nfet_03v3 w=6u l=0.28u
XM3P_2 s3n s2p s3t VSS nfet_03v3 w=6u l=0.28u
XM3P_3 s3n s2p s3t VSS nfet_03v3 w=6u l=0.28u
XM3N_0 s3p s2n s3t VSS nfet_03v3 w=6u l=0.28u
XM3N_1 s3p s2n s3t VSS nfet_03v3 w=6u l=0.28u
XM3N_2 s3p s2n s3t VSS nfet_03v3 w=6u l=0.28u
XM3N_3 s3p s2n s3t VSS nfet_03v3 w=6u l=0.28u
XR3P vhc s3n VSS ppolyf_u_1k r_width=1.5u r_length=1.32u
XR3N vhc s3p VSS ppolyf_u_1k r_width=1.5u r_length=1.32u

XM5TP_0  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_1  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_2  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_3  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_4  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_5  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_6  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_7  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_8  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TP_9  s5tp nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5PN1_0 m5p s3n s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN1_1 m5p s3n s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN1_2 m5p s3n s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN1_3 m5p s3n s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN2_0 c5p s3p s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN2_1 c5p s3p s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN2_2 c5p s3p s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PN2_3 c5p s3p s5tp VSS nfet_03v3 w=6u l=0.28u
XM5PP1_0 m5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP1_1 m5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP1_2 m5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP1_3 m5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP2_0 c5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP2_1 c5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP2_2 c5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5PP2_3 c5p m5p VDD VDD pfet_03v3 w=6u l=0.28u
XM5P_OFF m5p en_l VDD VDD pfet_03v3 w=2u l=0.28u
XM5P_HI  c5p en_l VDD VDD pfet_03v3 w=2u l=0.28u

XM5TN_0  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_1  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_2  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_3  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_4  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_5  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_6  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_7  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_8  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5TN_9  s5tn nb VSS VSS nfet_03v3 w=6u l=0.5u
XM5NN1_0 m5n s3p s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN1_1 m5n s3p s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN1_2 m5n s3p s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN1_3 m5n s3p s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN2_0 c5n s3n s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN2_1 c5n s3n s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN2_2 c5n s3n s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NN2_3 c5n s3n s5tn VSS nfet_03v3 w=6u l=0.28u
XM5NP1_0 m5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP1_1 m5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP1_2 m5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP1_3 m5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP2_0 c5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP2_1 c5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP2_2 c5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5NP2_3 c5n m5n VDD VDD pfet_03v3 w=6u l=0.28u
XM5N_OFF m5n en_l VDD VDD pfet_03v3 w=2u l=0.28u
XM5N_HI  c5n en_l VDD VDD pfet_03v3 w=2u l=0.28u

XP6P_0 d6p c5p VDD VDD pfet_03v3 w=6u l=0.28u
XP6P_1 d6p c5p VDD VDD pfet_03v3 w=6u l=0.28u
XP6P_2 d6p c5p VDD VDD pfet_03v3 w=6u l=0.28u
XP6P_3 d6p c5p VDD VDD pfet_03v3 w=6u l=0.28u
XN6P_0 d6p c5p VSS VSS nfet_03v3 w=4.85u l=0.28u
XN6P_1 d6p c5p VSS VSS nfet_03v3 w=4.85u l=0.28u
XP6N_0 d6n c5n VDD VDD pfet_03v3 w=6u l=0.28u
XP6N_1 d6n c5n VDD VDD pfet_03v3 w=6u l=0.28u
XP6N_2 d6n c5n VDD VDD pfet_03v3 w=6u l=0.28u
XP6N_3 d6n c5n VDD VDD pfet_03v3 w=6u l=0.28u
XN6N_0 d6n c5n VSS VSS nfet_03v3 w=5.15u l=0.28u
XN6N_1 d6n c5n VSS VSS nfet_03v3 w=5.15u l=0.28u

XP7P_0 d7p d6p VDD VDD pfet_03v3 w=6u l=0.28u
XP7P_1 d7p d6p VDD VDD pfet_03v3 w=6u l=0.28u
XP7P_2 d7p d6p VDD VDD pfet_03v3 w=6u l=0.28u
XP7P_3 d7p d6p VDD VDD pfet_03v3 w=6u l=0.28u
XN7P_0 d7p d6p VSS VSS nfet_03v3 w=6u l=0.28u
XN7P_1 d7p d6p VSS VSS nfet_03v3 w=6u l=0.28u
XP7N_0 d7n d6n VDD VDD pfet_03v3 w=6u l=0.28u
XP7N_1 d7n d6n VDD VDD pfet_03v3 w=6u l=0.28u
XP7N_2 d7n d6n VDD VDD pfet_03v3 w=6u l=0.28u
XP7N_3 d7n d6n VDD VDD pfet_03v3 w=6u l=0.28u
XN7N_0 d7n d6n VSS VSS nfet_03v3 w=6u l=0.28u
XN7N_1 d7n d6n VSS VSS nfet_03v3 w=6u l=0.28u

XP8P_0 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_1 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_2 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_3 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_4 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_5 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_6 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XP8P_7 lo_gp d7p VDD VDD pfet_03v3 w=6u l=0.28u
XN8P_0 lo_gp d7p VSS VSS nfet_03v3 w=6u l=0.28u
XN8P_1 lo_gp d7p VSS VSS nfet_03v3 w=6u l=0.28u
XN8P_2 lo_gp d7p VSS VSS nfet_03v3 w=6u l=0.28u
XN8P_3 lo_gp d7p VSS VSS nfet_03v3 w=6u l=0.28u
XP8N_0 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_1 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_2 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_3 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_4 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_5 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_6 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XP8N_7 lo_gn d7n VDD VDD pfet_03v3 w=6u l=0.28u
XN8N_0 lo_gn d7n VSS VSS nfet_03v3 w=6u l=0.28u
XN8N_1 lo_gn d7n VSS VSS nfet_03v3 w=6u l=0.28u
XN8N_2 lo_gn d7n VSS VSS nfet_03v3 w=6u l=0.28u
XN8N_3 lo_gn d7n VSS VSS nfet_03v3 w=6u l=0.28u
.ends
"""
(WORK / 'lorst_ref.spice').write_text(SPICE_REF)

FET_OPTS = 'guard 1 topc 0 botc 1 full_metal 1 gate_to_polycont 0.6 gate_extension 0.8 diff_gate_space 0.3'
PRIMS = {
    'p2_1':    ('mos', f'gf180mcu::pfet_03v3 w 2 l 0.28 nf 1 {FET_OPTS}', 1),
    'p6_4':    ('mos', f'gf180mcu::pfet_03v3 w 6 l 0.28 nf 4 {FET_OPTS}', 4),
    'p6_8':    ('mos', f'gf180mcu::pfet_03v3 w 6 l 0.28 nf 8 {FET_OPTS}', 8),
    'p6_16':   ('mos', f'gf180mcu::pfet_03v3 w 6 l 0.28 nf 16 {FET_OPTS}', 16),
    'n1_1':    ('mos', f'gf180mcu::nfet_03v3 w 1 l 0.28 nf 1 {FET_OPTS}', 1),
    'n2_1':    ('mos', f'gf180mcu::nfet_03v3 w 2 l 0.28 nf 1 {FET_OPTS}', 1),
    'n4_1':    ('mos', f'gf180mcu::nfet_03v3 w 4 l 0.28 nf 1 {FET_OPTS}', 1),
    'n4p85_2': ('mos', f'gf180mcu::nfet_03v3 w 4.85 l 0.28 nf 2 {FET_OPTS}', 2),
    'n5p15_2': ('mos', f'gf180mcu::nfet_03v3 w 5.15 l 0.28 nf 2 {FET_OPTS}', 2),
    'n6_2':    ('mos', f'gf180mcu::nfet_03v3 w 6 l 0.28 nf 2 {FET_OPTS}', 2),
    'n6_4':    ('mos', f'gf180mcu::nfet_03v3 w 6 l 0.28 nf 4 {FET_OPTS}', 4),
    'nb6_1':   ('mos', f'gf180mcu::nfet_03v3 w 6 l 0.5 nf 1 {FET_OPTS}', 1),
    'nt6_10':  ('mos', f'gf180mcu::nfet_03v3 w 6 l 0.5 nf 10 {FET_OPTS}', 10),
    'r1p32':   ('res', 'gf180mcu::ppolyf_u_1k w 1.5 l 1.32 guard 1 full_metal 1', 1),
    'r4p2':    ('res', 'gf180mcu::ppolyf_u_1k w 1 l 4.2 guard 1 full_metal 1', 1),
    'r4p5':    ('res', 'gf180mcu::ppolyf_u_1k w 1 l 4.5 guard 1 full_metal 1', 1),
    'mim_p':   ('cap_p', 'gf180mcu::cap_mim_2p0fF w 7.0 l 9.5', 1),
    'mim_n':   ('cap_n', 'gf180mcu::cap_mim_2p0fF w 7.0 l 9.5', 1),
}

cmds = ['crashbackups stop', 'load ws']
for k, (kind, gen, nf) in PRIMS.items():
    cmds += [f'set c [magic::gencell_makecell {gen}]', 'load $c', f'save raw_{k}', 'load ws']
cmds.append('quit -noprompt')
(WORK / 'gen_raw.tcl').write_text('\n'.join(cmds) + '\n')
run_magic('gen_raw.tcl')

meta = {}
wrap_cmds = ['crashbackups stop']
for k, (kind, _, nf) in PRIMS.items():
    rc = parse_mag_rects(WORK / f'raw_{k}.mag')
    every = [a for v in rc.values() for a in v]
    bbox = [min(a[0] for a in every), min(a[1] for a in every),
            max(a[2] for a in every), max(a[3] for a in every)]
    D = Draw()
    if kind == 'mos':
        dk = 'pdiffc' if k.startswith('p') else 'ndiffc'
        sd = sorted(rc[dk], key=lambda a: a[0])
        xs = [snap((a[0] + a[2]) / 2.0) for a in sd]
        ylo, yhi = min(a[1] for a in sd), max(a[3] for a in sd)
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

        if nf == 1:
            yc = snap((ylo + yhi) / 2.0)
            sx = snap(xs[0] - 0.34)
            dx = snap(xs[1] + 0.34)
            D.via12(gx, gy)
            D.via12(xs[0], yc)
            D.rect('metal2', sx - 0.20, yc - 0.22, xs[0] + 0.20, yc + 0.22)
            D.via12(xs[1], yc)
            D.rect('metal2', xs[1] - 0.20, yc - 0.22, dx + 0.20, yc + 0.22)
            pins = {'S': (sx, yc), 'G': (gx, gy), 'D': (dx, yc)}
        else:
            ys = snap(ylo + 0.34)
            yd = snap(yhi - 0.34)
            D.rect('metal1', pcs[0][0] - 0.06, gy - 0.19, pcs[-1][2] + 0.06, gy + 0.19)
            D.via12(gx, gy)
            src_xs = xs[0::2]
            drn_xs = xs[1::2]
            for x in src_xs:
                D.via12(x, ys)
            D.rect('metal2', src_xs[0] - 0.22, ys - 0.22, src_xs[-1] + 0.22, ys + 0.22)
            for x in drn_xs:
                D.via12(x, yd)
            dx0 = min(drn_xs[0] - 0.22, drn_xs[0] - 0.36)
            dx1 = max(drn_xs[-1] + 0.22, drn_xs[-1] + 0.36)
            D.rect('metal2', dx0, yd - 0.22, dx1, yd + 0.22)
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
        meta[k] = dict(kind='mos', bbox=bbox, pins=pins, yb_bot=yb_bot, yb_top=yb_top, gxl_c=gxl_c, gxr_c=gxr_c,
                       width=round(gxr_c - gxl_c, 3), height=round(bbox[3] - bbox[1], 3))

    elif kind == 'res':
        pcs = sorted(rc['polycontact'], key=lambda a: a[1])
        nb_x, nb_y = snap((pcs[0][0] + pcs[0][2]) / 2.0), snap((pcs[0][1] + pcs[0][3]) / 2.0)
        pt_x, pt_y = snap((pcs[-1][0] + pcs[-1][2]) / 2.0), snap((pcs[-1][1] + pcs[-1][3]) / 2.0)
        m1_bot = min(rc['metal1'], key=lambda a: a[1])
        m1_top = max(rc['metal1'], key=lambda a: a[3])
        yb_bot = snap((m1_bot[1] + m1_bot[3]) / 2.0)
        yb_top = snap((m1_top[1] + m1_top[3]) / 2.0)
        m1all = rc['metal1'] + rc.get('psubdiffcont', []) + rc.get('nsubdiffcont', [])
        vbars = [a for a in m1all if (a[3] - a[1]) > 0.4 * (bbox[3] - bbox[1])]
        gxl_c = snap((min(vbars, key=lambda a: a[0])[0] + min(vbars, key=lambda a: a[0])[2]) / 2.0)
        gxr_c = snap((max(vbars, key=lambda a: a[2])[0] + max(vbars, key=lambda a: a[2])[2]) / 2.0)
        nx = snap(nb_x - 0.40)
        px = snap(pt_x + 0.40)
        D.via12(nb_x, nb_y)
        D.rect('metal2', nx - 0.22, nb_y - 0.22, nb_x + 0.22, nb_y + 0.22)
        D.via12(pt_x, pt_y)
        D.rect('metal2', pt_x - 0.22, pt_y - 0.22, px + 0.22, pt_y + 0.22)
        wrap_cmds += [f'load raw_{k}', 'snap internal'] + D.cmds + [f'save prim_{k}']
        meta[k] = dict(kind='res', bbox=bbox, pins={'N': (nx, nb_y), 'P': (px, pt_y)},
                       yb_bot=yb_bot, yb_top=yb_top, gxl_c=gxl_c, gxr_c=gxr_c,
                       width=round(gxr_c - gxl_c, 3), height=round(bbox[3] - bbox[1], 3))

    else:
        mim_r = rc.get('mimcap', []) + rc.get('mimcapcontact', [])
        mim = [min(a[0] for a in mim_r), min(a[1] for a in mim_r), max(a[2] for a in mim_r), max(a[3] for a in mim_r)]
        m4 = [min(a[0] for a in rc['metal4']), min(a[1] for a in rc['metal4']),
              max(a[2] for a in rc['metal4']), max(a[3] for a in rc['metal4'])]
        y_tab = snap(m4[1] - 1.50)
        if kind == 'cap_p':
            # mim=[-4.10..+2.90], m4=[-4.70..+4.70]: a2p at -3.10 (x=179.20), low-Z s1p shield at -0.80 (x=181.50)
            x_top = snap((mim[0] + mim[2]) / 2.0 - 2.50)
            x_bot = snap((mim[0] + mim[2]) / 2.0 - 0.20)
        else:
            # a2n at +1.80 (x=184.10, 4.90 um from a2p with s1p shielding between!), s1n at +4.00 (x=186.30)
            x_top = snap((mim[0] + mim[2]) / 2.0 + 2.40)
            x_bot = snap(m4[2] - 0.70)
        D.rect('metal5', x_top - 0.30, y_tab - 0.24, x_top + 0.30, mim[1] + 1.20)
        D.via45(x_top, y_tab)
        D.via34(x_top, y_tab)
        D.rect('metal4', x_bot - 0.30, y_tab - 0.24, x_bot + 0.30, m4[1] + 0.20)
        D.rect('metal4', x_bot - 0.45, m4[1] - 0.15, x_bot + 0.45, m4[1] + 0.05)
        D.via34(x_bot, y_tab)
        wrap_cmds += [f'load raw_{k}', 'snap internal'] + D.cmds + [f'save prim_{k}']
        meta[k] = dict(kind='cap', bbox=[m4[0], y_tab - 0.30, m4[2], m4[3]], pins={'TOP': (x_top, y_tab), 'BOT': (x_bot, y_tab)})

wrap_cmds.append('quit -noprompt')
(WORK / 'wrap_prims.tcl').write_text('\n'.join(wrap_cmds) + '\n')
run_magic('wrap_prims.tcl')

# Row 0: All 3 60u-tail CML pairs + XR3P/N + XR2P/N sit contiguously in [95.6..175.2] (<175.45), and BOTH XR1P & XR1N sit side-by-side at [178.15..184.7]!
ROW0_DEVS = [
    ('XINV_N', 'n1_1',   {'D': 'en_l', 'G': 'enb',  'S': 'VSS'}),
    ('XMN_NB', 'n2_1',   {'D': 'nb',   'G': 'enb',  'S': 'VSS'}),
    ('XM1T',   'nt6_10', {'D': 's1t',  'G': 'nb',   'S': 'VSS'}),
    ('XM1P',   'n6_4',   {'D': 's1n',  'G': 'lo_p', 'S': 's1t'}),
    ('XM1N',   'n6_4',   {'D': 's1p',  'G': 'lo_n', 'S': 's1t'}),
    ('XM3T',   'nt6_10', {'D': 's3t',  'G': 'nb',   'S': 'VSS'}),
    ('XM3P',   'n6_4',   {'D': 's3n',  'G': 's2p',  'S': 's3t'}),
    ('XM3N',   'n6_4',   {'D': 's3p',  'G': 's2n',  'S': 's3t'}),
    ('XR3P',   'r1p32',  {'P': 'vhc',  'N': 's3n'}),
    ('XR3N',   'r1p32',  {'P': 'vhc',  'N': 's3p'}),
    ('XM2T',   'nt6_10', {'D': 's2t',  'G': 'nb',   'S': 'VSS'}),
    ('XM2P',   'n6_4',   {'D': 's2n',  'G': 'a2p',  'S': 's2t'}),
    ('XM2N',   'n6_4',   {'D': 's2p',  'G': 'a2n',  'S': 's2t'}),
    ('XR2P',   'r1p32',  {'P': 'vhc',  'N': 's2n'}),
    ('XR2N',   'r1p32',  {'P': 'vhc',  'N': 's2p'}),
    ('XR1P',   'r1p32',  {'P': 'vhc',  'N': 's1n'}),
    ('XR1N',   'r1p32',  {'P': 'vhc',  'N': 's1p'}),
]

# Row 1: Strict X-zone isolation so lo_gp (<=109.95) & lo_gn (>=162.8) have ZERO overlap with c5p (113.5..124) & c5n (150..158),
# and XRAC_P/XRAC_N sit in the right sub-segment (x>=178) right above isolated XCAP_P/N!
ROW1_DEVS = [
    ('XMB',    'nb6_1',   {'D': 'nb',    'G': 'nb',     'S': 'VSS'}),
    ('XRB_1',  'r4p2',    {'P': 'rb1',   'N': 'nb'}),
    ('XRB_0',  'r4p2',    {'P': 'vbt',   'N': 'rb1'}),
    ('XN8P',   'n6_4',    {'D': 'lo_gp', 'G': 'd7p',    'S': 'VSS'}),
    ('XN7P',   'n6_2',    {'D': 'd7p',   'G': 'd6p',    'S': 'VSS'}),
    ('XN6P',   'n4p85_2', {'D': 'd6p',   'G': 'c5p',    'S': 'VSS'}),
    ('XM5PN2', 'n6_4',    {'D': 'c5p',   'G': 's3p',    'S': 's5tp'}),
    ('XM5PN1', 'n6_4',    {'D': 'm5p',   'G': 's3n',    'S': 's5tp'}),
    ('XM5TP',  'nt6_10',  {'D': 's5tp',  'G': 'nb',     'S': 'VSS'}),
    ('XM5TN',  'nt6_10',  {'D': 's5tn',  'G': 'nb',     'S': 'VSS'}),
    ('XM5NN1', 'n6_4',    {'D': 'm5n',   'G': 's3p',    'S': 's5tn'}),
    ('XM5NN2', 'n6_4',    {'D': 'c5n',   'G': 's3n',    'S': 's5tn'}),
    ('XN6N',   'n5p15_2', {'D': 'd6n',   'G': 'c5n',    'S': 'VSS'}),
    ('XN7N',   'n6_2',    {'D': 'd7n',   'G': 'd6n',    'S': 'VSS'}),
    ('XN8N',   'n6_4',    {'D': 'lo_gn', 'G': 'd7n',    'S': 'VSS'}),
    ('XRV1',   'r4p5',    {'P': 'vbt',   'N': 'vcm_lo'}),
    ('XRV2_0', 'r4p5',    {'P': 'vcm_lo','N': 'rv2m'}),
    ('XRV2_1', 'r4p5',    {'P': 'rv2m',  'N': 'vcm_b'}),
    ('XMN_VB', 'n4_1',    {'D': 'vcm_b', 'G': 'en_l',   'S': 'VSS'}),
    ('XRAC_P', 'r4p5',    {'P': 'a2p',   'N': 'vcm_lo'}),
    ('XRAC_N', 'r4p5',    {'P': 'a2n',   'N': 'vcm_lo'}),
]

# Row 2: Vertically aligned 1-to-1 above Row 1 X-zones (lo_gp <=109.95, c5p 115..124, c5n 148..156, lo_gn >=162.8)!
ROW2_DEVS = [
    ('XBP',      'p6_4',  {'D': 'vbt',   'G': 'enb',  'S': 'VDD'}),
    ('XP8P',     'p6_8',  {'D': 'lo_gp', 'G': 'd7p',  'S': 'VDD'}),
    ('XP7P',     'p6_4',  {'D': 'd7p',   'G': 'd6p',  'S': 'VDD'}),
    ('XP6P',     'p6_4',  {'D': 'd6p',   'G': 'c5p',  'S': 'VDD'}),
    ('XM5P_HI',  'p2_1',  {'D': 'c5p',   'G': 'en_l', 'S': 'VDD'}),
    ('XM5PP2',   'p6_4',  {'D': 'c5p',   'G': 'm5p',  'S': 'VDD'}),
    ('XM5P_OFF', 'p2_1',  {'D': 'm5p',   'G': 'en_l', 'S': 'VDD'}),
    ('XM5PP1',   'p6_4',  {'D': 'm5p',   'G': 'm5p',  'S': 'VDD'}),
    ('XHP_A',    'p6_8',  {'D': 'vhc',   'G': 'enb',  'S': 'VDD'}),
    ('XM5NP1',   'p6_4',  {'D': 'm5n',   'G': 'm5n',  'S': 'VDD'}),
    ('XM5N_OFF', 'p2_1',  {'D': 'm5n',   'G': 'en_l', 'S': 'VDD'}),
    ('XM5NP2',   'p6_4',  {'D': 'c5n',   'G': 'm5n',  'S': 'VDD'}),
    ('XM5N_HI',  'p2_1',  {'D': 'c5n',   'G': 'en_l', 'S': 'VDD'}),
    ('XP6N',     'p6_4',  {'D': 'd6n',   'G': 'c5n',  'S': 'VDD'}),
    ('XP7N',     'p6_4',  {'D': 'd7n',   'G': 'd6n',  'S': 'VDD'}),
    ('XP8N',     'p6_8',  {'D': 'lo_gn', 'G': 'd7n',  'S': 'VDD'}),
    ('XINV_P',   'p2_1',  {'D': 'en_l',  'G': 'enb',  'S': 'VDD'}),
    ('XHP_B',    'p6_8',  {'D': 'vhc',   'G': 'enb',  'S': 'VDD'}),
]

ROW_SPECS = [
    (0, 360.85, 361.20, 369.60, 'VSS', ROW0_DEVS),
    (1, 370.30, 370.65, 379.35, 'VSS', ROW1_DEVS),
    (2, 380.30, 380.65, 389.25, 'VDD', ROW2_DEVS),
]

PORT_M5_X = {
    'VSS':   108.20,
    'lo_gp': 109.95,
    'lo_p':  124.35,
    'lo_n':  143.80,
    'VDD':   152.00,
    'lo_gn': 163.85,
    'enb':   174.45,
}

D_rows = Draw()
inst_cmds = []
band_pins = {0: [], 1: [], 2: []}
X_START = 95.45

for r, y_bot, ym4_lo, ym4_hi, body_net, devs in ROW_SPECS:
    prev_gxr = None
    segments = []  # [(gx_min, gx_max)]
    cur_min, row_yb, row_yt = None, None, 0.0
    for idx, (iname, pkey, tmap) in enumerate(devs):
        m = meta[pkey]
        cy = snap(y_bot - m['bbox'][1])
        cx = snap(X_START - m['bbox'][0]) if idx == 0 else snap(prev_gxr - m['gxl_c'])
        # Keep M3 pins clear of external pt_rxmix_q M3 wire at x=[176.13..177.25] (keepout [175.45..177.95]):
        dev_pxs = [snap(cx + m['pins'][t][0]) for t in tmap]
        if any(175.45 <= px <= 177.95 for px in dev_pxs):
            segments.append((cur_min, prev_gxr))
            # Start right sub-segment cleanly so leftmost pin >= 178.10 (and guard ring >= 177.50, zero M3 in [175.45..177.95]!)
            min_pin_rel = min(m['pins'][t][0] for t in tmap)
            cx = max(snap(178.15 - min_pin_rel), snap(prev_gxr + 1.10 - m['gxl_c']))
            cur_min = snap(cx + m['gxl_c'])
        elif cur_min is None:
            cur_min = snap(cx + m['gxl_c'])
            row_yb = snap(cy + m['yb_bot'])
        inst_cmds += [f'getcell prim_{pkey} child 0 0 parent {iu(cx)} {iu(cy)}', f'identify {iname}']
        for t, net in tmap.items():
            px, py = snap(cx + m['pins'][t][0]), snap(cy + m['pins'][t][1])
            assert not (175.45 <= px <= 177.95), (iname, t, px)
            band_pins[r].append((px, py, net, True))
        prev_gxr = snap(cx + m['gxr_c'])
        row_yt = max(row_yt, snap(cy + m['bbox'][3]))
    segments.append((cur_min, prev_gxr))
    print(f"  Row {r}: {len(devs)} devs, segments={segments}, top={row_yt:.2f}")
    assert prev_gxr <= 187.40, f"Row {r} exceeded x=187.40 ({prev_gxr:.2f})"
    assert row_yt <= 389.60, f"Row {r} exceeded y=389.60 ({row_yt:.2f})"
    for seg_min, seg_max in segments:
        for bx in (snap(seg_min), snap(seg_max)):
            for off in (0.0, -0.55, -0.95, 0.55, 0.95):
                cbx = snap(bx + off)
                if 96.15 <= cbx <= 187.4 and not (175.45 <= cbx <= 177.95) and all(abs(cbx - px) >= 0.72 for px, _, _, _ in band_pins[r]):
                    D_rows.rect('metal1', min(cbx, bx) - 0.19, row_yb - 0.19, max(cbx, bx) + 0.19, row_yb + 0.19)
                    D_rows.via12(cbx, row_yb)
                    band_pins[r].append((cbx, row_yb, body_net, True))
                    break

D = Draw()
D.cmds.extend(D_rows.cmds)

# Place two 7.0u x 9.6u (134.4 fF) MIM caps in isolated Right MIM Bay (x=177.5..187.2, y=317.5..347.5), >17 um clear of lo_gn!
print("mim_p pins:", meta['mim_p']['pins'], "mim_n pins:", meta['mim_n']['pins'], "bbox:", meta['mim_p']['bbox'])
cap_placements = [
    ('XCAP_P', 'mim_p', 182.30, 323.50, {'TOP': 'a2p', 'BOT': 's1p'}),
    ('XCAP_N', 'mim_n', 182.30, 339.20, {'TOP': 'a2n', 'BOT': 's1n'}),
]
boundary_m5_anchors = collections.defaultdict(list)
for cname, ckey, cx, cy, cmap in cap_placements:
    b = meta[ckey]['bbox']
    print(f"  {cname} bbox=[{cx+b[0]:.2f}, {cy+b[1]:.2f} .. {cx+b[2]:.2f}, {cy+b[3]:.2f}]")
    assert cx + b[0] >= 177.4 and cx + b[2] <= 187.3 and cy + b[3] <= 348.5
    inst_cmds += [f'getcell prim_{ckey} child 0 0 parent {iu(cx)} {iu(cy)}', f'identify {cname}']
    for t, net in cmap.items():
        px, py = snap(cx + meta[ckey]['pins'][t][0]), snap(cy + meta[ckey]['pins'][t][1])
        assert px >= 178.10 and px <= 187.20, (cname, t, px)
        y_land = 360.05
        D.rect('metal3', px - 0.20, py - 0.22, px + 0.20, y_land + 0.22)
        D.via34(px, y_land)
        D.rect('metal4', px - 0.34, y_land - 0.20, px + 0.34, y_land + 0.20)
        D.via45(px, y_land)
        boundary_m5_anchors[net].append((px, y_land))

nets_in_rows = collections.defaultdict(set)
for r in (0, 1, 2):
    for _, _, net, _ in band_pins[r]:
        nets_in_rows[net].add(r)

m5_x_for_net = {}
used_m5_x = []
for net, anchors in boundary_m5_anchors.items():
    x0 = anchors[0][0]
    m5_x_for_net[net] = x0
    used_m5_x.append(x0)
for net, x0 in PORT_M5_X.items():
    m5_x_for_net[net] = x0
    used_m5_x.append(x0)

for net, rset in sorted(nets_in_rows.items()):
    if net in m5_x_for_net:
        continue
    if len(rset) >= 2:
        all_xs = [px for r in rset for px, _, n, _ in band_pins[r] if n == net]
        target = snap(sum(all_xs) / len(all_xs))
        best_x = None
        for k in range(250):
            for sgn in (1, -1):
                cand = snap(target + sgn * k * 0.25)
                if 96.5 <= cand <= 174.5 and all(abs(cand - ux) >= 1.15 for ux in used_m5_x):
                    best_x = cand
                    break
            if best_x is not None:
                break
        assert best_x is not None, f"No M5 column for {net}"
        m5_x_for_net[net] = best_x
        used_m5_x.append(best_x)

min_m5_gap = min(abs(a - b) for i, a in enumerate(used_m5_x) for b in used_m5_x[i + 1:])
print(f"  Assigned {len(m5_x_for_net)} vertical M5 stitch columns (min gap={min_m5_gap:.2f} um; s2p/s2n intra-row={('s2p' not in m5_x_for_net and 's2n' not in m5_x_for_net)})")
assert min_m5_gap >= 1.05, used_m5_x

m5_y_spans = collections.defaultdict(list)
for net, anchors in boundary_m5_anchors.items():
    for _, ya in anchors:
        m5_y_spans[net].append(ya)
for net, x0 in PORT_M5_X.items():
    m5_y_spans[net].append(360.05)

for r, y_bot, ym4_lo, ym4_hi, body_net, devs in ROW_SPECS:
    by_net = collections.defaultdict(list)
    for px, py, net, v23 in band_pins[r]:
        by_net[net].append((px, py, v23))
    ivs = []
    for net, pts in by_net.items():
        xs = [p[0] for p in pts]
        if net in m5_x_for_net:
            xs.append(m5_x_for_net[net])
        xlo, xhi = min(xs) - 0.24, max(xs) + 0.24
        if xhi - xlo < 0.90:
            mid = snap((xlo + xhi) / 2.0)
            xlo, xhi = mid - 0.45, mid + 0.45
        if xlo < 95.85:
            xlo, xhi = 95.85, max(xhi, 96.75)
        ivs.append((xlo, xhi, net))
    tracks = []
    net_trk = {}
    for xlo, xhi, net in sorted(ivs):
        ti = 0
        while ti < len(tracks) and tracks[ti] + 0.55 >= xlo:
            ti += 1
        if ti == len(tracks):
            tracks.append(xhi)
        else:
            tracks[ti] = xhi
        net_trk[net] = (ti, xlo, xhi)
    pitch = 0.66
    max_y = ym4_lo + (len(tracks) - 1) * pitch
    print(f"  Row {r}: packed {len(by_net)} nets into {len(tracks)} M4 tracks (y={ym4_lo:.2f}..{max_y:.2f} <= {ym4_hi:.2f})")
    assert max_y <= ym4_hi + 0.05, f"Row {r} M4 overflow: {max_y} > {ym4_hi}"

    for net, pts in by_net.items():
        ti, xlo, xhi = net_trk[net]
        ym4 = snap(ym4_lo + ti * pitch)
        D.rect('metal4', xlo, ym4 - 0.18, xhi, ym4 + 0.18)
        if net in m5_x_for_net:
            xm5 = m5_x_for_net[net]
            D.via45(xm5, ym4)
            m5_y_spans[net].append(ym4)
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
for net, xm5 in m5_x_for_net.items():
    ys = m5_y_spans[net]
    ylo, yhi = min(ys) - 0.30, max(ys) + 0.30
    if yhi - ylo < 1.30:
        mid = snap((ylo + yhi) / 2.0)
        ylo, yhi = mid - 0.65, mid + 0.65
    D.rect('metal5', xm5 - 0.25, ylo, xm5 + 0.25, yhi)
    if net in PORT_M5_X:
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
    'puts "LORST_FLAT_MAGIC_DRC: [drc list count total]"',
    'set drcres2 [drc listall why]',
    'foreach {err coords} $drcres2 { puts "  FLAT_ERR: $err ([llength $coords]) -> [lindex $coords 0]" }',
    'save pt_rxmix_lorst',
    'cif ostyle gdsii',
    'gds write /work/pt_rxmix_lorst.gds',
    'extract do local', 'extract all',
    'ext2spice lvs', 'ext2spice subcircuit top on',
    'ext2spice -o /work/lorst_extracted.spice',
    'quit -noprompt',
]
(WORK / 'build_lorst.tcl').write_text('\n'.join(build_tcl) + '\n')
out_log = run_magic('build_lorst.tcl')
for line in out_log.splitlines():
    if 'LORST_' in line or 'ERR:' in line:
        print(line)
assert 'LORST_FLAT_MAGIC_DRC: 0' in out_log

setup = str(PDK / 'libs.tech/netgen/gf180mcuD_setup.tcl')
p_lvs = subprocess.run(
    ['/usr/local/bin/netgen', '-batch', 'lvs',
     f'{WORK}/lorst_extracted.spice pt_rxmix_lorst',
     f'{WORK}/lorst_ref.spice pt_rxmix_lorst',
     setup, f'{WORK}/netgen_lvs.txt'],
    capture_output=True, text=True
)
lvs_txt = (WORK / 'netgen_lvs.txt').read_text()
print("Netgen LVS:", lvs_txt[lvs_txt.rfind('Final result:'):].splitlines()[0])
assert 'Circuits match uniquely.' in lvs_txt

for deck_name, deck_sw in [('main', 'all,-antenna,-density,-cup'), ('antenna', 'antenna')]:
    rep = WORK / f'kl_{deck_name}.lyrdb'
    p_kl = subprocess.run([
        '/Users/rwalters/.local/bin/klayout', '-b',
        '-r', str(PDK / 'libs.tech/klayout/tech/drc/gf180mcu.drc'),
        '-rd', f'input={WORK}/pt_rxmix_lorst.gds',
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
    print(f"KLayout DRC ({deck_name}): exit={p_kl.returncode}, total={sum(cnt.values())}, rules={dict(cnt)}")
    assert sum(cnt.values()) == 0
