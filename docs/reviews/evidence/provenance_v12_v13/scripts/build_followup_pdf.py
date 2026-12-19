#!/usr/bin/env python3
"""Build the Svalbard GF180MCU (G803) follow-up provenance, RX I/Q skew & CDR bring-up PDF report."""
from __future__ import annotations

import argparse
import html
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

EVIDENCE_DIR = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[5]
SPICE_JSON = EVIDENCE_DIR / 'v12_normal_rx_iq_skew_and_cal.json'
DEFAULT_OUT_PDF = REPO / 'docs/reviews/svalbard-v12-v13-followup-qa-and-release-ledger.pdf'

def load_spice_map() -> dict[str, dict]:
    rows = json.loads(SPICE_JSON.read_text())
    return {r['tag']: r for r in rows}


def build_iq_svg(sp: dict[str, dict]) -> str:
    """Two-panel vector SVG figure:
    Panel A: Normal-RX I/Q phase skew vs baseband frequency (1..10 MHz) across RX load configs (TT & SS).
    Panel B: On-chip bbfilter_{i,q}.trim.cut 5 MHz phase-skew calibration curves (max_tlef TT).
    """
    # Panel A geometry: x in [52, 332] for f in [1, 10] MHz; y in [34, 204] for skew in [-10, 120] deg
    def px_a(f_mhz: float) -> float:
        return 52.0 + (f_mhz - 1.0) / 9.0 * 280.0

    def py_a(deg: float) -> float:
        clamped = max(-10.0, min(120.0, deg))
        return 204.0 - (clamped - (-10.0)) / 130.0 * 170.0

    freqs = [('1MHz', 1.0), ('2.5MHz', 2.5), ('5MHz', 5.0), ('8.5MHz', 8.5), ('10MHz', 10.0)]

    def poly_a(tag: str) -> tuple[str, list[tuple[float, float, float]]]:
        d = sp[tag]['phase_skew_deg_by_freq']
        pts = [(px_a(fv), py_a(d[fk]), d[fk]) for fk, fv in freqs]
        s = ' '.join(f'{x:.1f},{y:.1f}' for x, y, _ in pts)
        return s, pts

    curves_a = [
        ('rx_max_rx_full_lna_hib1_cut8_max_tlef_tt_3.3V_27C', '#dc2626', '2.2', 'none', 'Max load (TT max): +29.7°'),
        ('rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_tt_3.3V_27C', '#d97706', '2.0', 'none', 'LNA lo + hib=0 (TT max): +22.1°'),
        ('rx_ext_lna_byp_hib0_cut8_max_tlef_ss_3.15V_85C', '#7c3aed', '1.9', '4,2.5', 'Ext-LNA byp (SS 3.15V): +18.2°'),
        ('rx_ext_lna_byp_hib0_cut8_max_tlef_tt_3.3V_27C', '#2563eb', '2.2', 'none', 'Ext-LNA byp (TT max): +9.2°'),
        ('rx_ext_lna_byp_hib0_cut8_nom_tlef_tt_3.3V_27C', '#0284c7', '1.8', '3,2', 'Ext-LNA byp (TT nom): +4.2°'),
        ('rx_ext_lna_byp_s23_cut8_max_tlef_tt_3.3V_27C', '#16a34a', '1.9', 'none', 'Ext-LNA + biquad byp: +2.5°'),
        ('v14_negctrl_max_rx_cut8_max_tlef_tt_3.3V_27C', '#0f172a', '1.8', '2,2', 'pt_rf-v14 strapped ctrl: -1.4°'),
    ]

    # Panel B geometry: x in [408, 688] for delta_code in [0, 24] (code 8..32 on Q, or 8..0 on I); y in [34, 204] for skew in [-85, +30] deg
    def px_b(code_val: float) -> float:
        # Plot actual trim code 0..24 on horizontal axis!
        return 408.0 + (code_val / 24.0) * 280.0

    def py_b(deg: float) -> float:
        clamped = max(-85.0, min(30.0, deg))
        return 204.0 - (clamped - (-85.0)) / 115.0 * 170.0

    # Curve B1: Raising bbfilter_q.trim.cut (8 -> 24) on reduced_rx_lnalo1_hib0 (max_tlef TT, cut_i = 8)
    q_pts_lnalo = [
        (8, sp['rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_tt_3.3V_27C']['phase_skew_deg_by_freq']['5MHz']),
        (10, sp['cal_rx_lnalo1_cut8_vs_q10_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (12, sp['cal_rx_lnalo1_cut8_vs_q12_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (14, sp['cal_rx_lnalo1_cut8_vs_q14_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (16, sp['cal_rx_lnalo1_cut8_vs_q16_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (20, sp['cal_rx_lnalo1_cut8_vs_q20_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (24, sp['cal_rx_lnalo1_cut8_vs_q24_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
    ]
    # Curve B2: Lowering bbfilter_i.trim.cut (8 -> 0) on reduced_rx_lnalo1_hib0 (max_tlef TT, cut_q = 8)
    i_pts_lnalo = [
        (0, sp['cal_rx_lnalo1_cuti0_vs_q8_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (2, sp['cal_rx_lnalo1_cuti2_vs_q8_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (4, sp['cal_rx_lnalo1_cuti4_vs_q8_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (6, sp['cal_rx_lnalo1_cuti6_vs_q8_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (8, sp['rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_tt_3.3V_27C']['phase_skew_deg_by_freq']['5MHz']),
    ]
    # Curve B3: Raising bbfilter_q.trim.cut (8 -> 20) on ext_lna_byp_hib0 (max_tlef TT, cut_i = 8)
    q_pts_ext = [
        (8, sp['rx_ext_lna_byp_hib0_cut8_max_tlef_tt_3.3V_27C']['phase_skew_deg_by_freq']['5MHz']),
        (10, sp['cal_rx_extlna_cut8_vs_q10_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (12, sp['cal_rx_extlna_cut8_vs_q12_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (14, sp['cal_rx_extlna_cut8_vs_q14_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (16, sp['cal_rx_extlna_cut8_vs_q16_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
        (20, sp['cal_rx_extlna_cut8_vs_q20_max_tlef_tt']['phase_skew_deg_by_freq']['5MHz']),
    ]

    svg = [
        '<svg viewBox="0 0 712 252" width="100%" xmlns="http://www.w3.org/2000/svg" style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; margin:5px 0 8px 0;">',
        '  <style>',
        '    .ax-title { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 8.5px; font-weight: 700; fill: #0f172a; }',
        '    .p-title  { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 9.5px; font-weight: 800; fill: #0f172a; }',
        '    .tick     { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 7.5px; fill: #475569; }',
        '    .leg      { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 6.8px; fill: #1e293b; }',
        '    .annot-g  { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 7.2px; font-weight: 700; fill: #15803d; }',
        '    .annot-r  { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 7.2px; font-weight: 700; fill: #b91c1c; }',
        '  </style>',
        '  <!-- Panel A Header -->',
        '  <text x="52" y="18" class="p-title">A. Normal-RX I/Q Phase Skew vs. Baseband Freq (cut=8)</text>',
        '  <rect x="52" y="34" width="280" height="170" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.8"/>',
    ]
    # Panel A gridlines
    for deg in (0, 20, 40, 60, 80, 100, 120):
        y = py_a(deg)
        stroke = '#94a3b8' if deg == 0 else '#e2e8f0'
        sw = '1.1' if deg == 0 else '0.7'
        svg.append(f'  <line x1="52" y1="{y:.1f}" x2="332" y2="{y:.1f}" stroke="{stroke}" stroke-width="{sw}"/>')
        svg.append(f'  <text x="47" y="{y + 2.5:.1f}" text-anchor="end" class="tick">{deg:+d}°</text>')
    for fm in (1.0, 2.5, 5.0, 7.5, 10.0):
        x = px_a(fm)
        svg.append(f'  <line x1="{x:.1f}" y1="34" x2="{x:.1f}" y2="204" stroke="#e2e8f0" stroke-width="0.7"/>')
        lbl = f'{fm:g}'
        svg.append(f'  <text x="{x:.1f}" y="215" text-anchor="middle" class="tick">{lbl}</text>')
    svg.append('  <text x="192" y="227" text-anchor="middle" class="ax-title">Baseband IF Frequency (MHz)</text>')
    svg.append('  <text x="14" y="119" text-anchor="middle" transform="rotate(-90 14 119)" class="ax-title">I/Q Phase Skew ∠H_Q/H_I (deg)</text>')

    for tag, col, sw, dash, _ in curves_a:
        pts_str, pts = poly_a(tag)
        da = '' if dash == 'none' else f' stroke-dasharray="{dash}"'
        svg.append(f'  <polyline fill="none" stroke="{col}" stroke-width="{sw}"{da} points="{pts_str}"/>')
        for x, y, _ in pts:
            svg.append(f'  <circle cx="{x:.1f}" cy="{y:.1f}" r="2.1" fill="{col}"/>')

    # Compact legend inside top-left of Panel A (right edge x=202 stays >14 px clear of red curve)
    svg.append('  <rect x="56" y="37" width="146" height="75" rx="3" fill="#ffffff" fill-opacity="0.94" stroke="#cbd5e1" stroke-width="0.7"/>')
    for idx, (_, col, sw, dash, label) in enumerate(curves_a):
        ly = 45.5 + idx * 9.8
        da = '' if dash == 'none' else f' stroke-dasharray="{dash}"'
        svg.append(f'  <line x1="61" y1="{ly:.1f}" x2="75" y2="{ly:.1f}" stroke="{col}" stroke-width="{sw}"{da}/>')
        svg.append(f'  <text x="79" y="{ly + 2.3:.1f}" class="leg">{html.escape(label)}</text>')

    # Panel B
    svg.append('  <!-- Panel B Header -->')
    svg.append('  <text x="408" y="18" class="p-title">B. On-Chip bbfilter.trim.cut Phase Calibration @ 5 MHz (TT max)</text>')
    svg.append('  <rect x="408" y="34" width="280" height="170" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.8"/>')
    for deg in (-80, -60, -40, -20, 0, 20):
        y = py_b(deg)
        stroke = '#16a34a' if deg == 0 else '#e2e8f0'
        sw = '1.2' if deg == 0 else '0.7'
        svg.append(f'  <line x1="408" y1="{y:.1f}" x2="688" y2="{y:.1f}" stroke="{stroke}" stroke-width="{sw}"/>')
        svg.append(f'  <text x="403" y="{y + 2.5:.1f}" text-anchor="end" class="tick">{deg:+d}°</text>')
    for code_v in (0, 4, 8, 12, 16, 20, 24):
        x = px_b(code_v)
        stroke = '#94a3b8' if code_v == 8 else '#e2e8f0'
        da = ' stroke-dasharray="2,2"' if code_v == 8 else ''
        svg.append(f'  <line x1="{x:.1f}" y1="34" x2="{x:.1f}" y2="204" stroke="{stroke}" stroke-width="0.7"{da}/>')
        svg.append(f'  <text x="{x:.1f}" y="215" text-anchor="middle" class="tick">{code_v}</text>')
    svg.append('  <text x="548" y="227" text-anchor="middle" class="ax-title">Swept Filter Cutoff Code (reset = 8; full range 0..127)</text>')
    svg.append('  <text x="369" y="119" text-anchor="middle" transform="rotate(-90 369 119)" class="ax-title">5 MHz I/Q Skew (deg)</text>')

    def draw_b(pts_list, col, dash='none'):
        s = ' '.join(f'{px_b(c):.1f},{py_b(v):.1f}' for c, v in pts_list)
        da = '' if dash == 'none' else f' stroke-dasharray="{dash}"'
        svg.append(f'  <polyline fill="none" stroke="{col}" stroke-width="2.1"{da} points="{s}"/>')
        for c, v in pts_list:
            svg.append(f'  <circle cx="{px_b(c):.1f}" cy="{py_b(v):.1f}" r="2.3" fill="{col}"/>')

    draw_b(q_pts_lnalo, '#d97706')
    draw_b(i_pts_lnalo, '#dc2626', '4,2.5')
    draw_b(q_pts_ext, '#2563eb')

    # Highlight zero-skew null points
    x_null12, y_null12 = px_b(12), py_b(0.07)
    svg.append(f'  <circle cx="{x_null12:.1f}" cy="{y_null12:.1f}" r="4.3" fill="none" stroke="#16a34a" stroke-width="1.6"/>')
    svg.append(f'  <text x="{x_null12 + 5:.1f}" y="{y_null12 - 5:.1f}" class="annot-g">cut_q=12 → +0.07°</text>')
    x_lim0, y_lim0 = px_b(0), py_b(-19.49)
    svg.append(f'  <text x="{x_lim0 + 4:.1f}" y="{y_lim0 + 10:.1f}" class="annot-r">cut_i=0 hard stop (-19.5°)</text>')

    # Legend inside bottom-left of Panel B (right edge x=607 stays >17 px clear of blue curve)
    svg.append('  <rect x="413" y="158" width="194" height="41" rx="3" fill="#ffffff" fill-opacity="0.94" stroke="#cbd5e1" stroke-width="0.7"/>')
    b_leg = [
        ('#d97706', 'none', 'Raise cut_q 8→24 (LNA lo, cut_i=8): → code 127'),
        ('#dc2626', '4,2.5', 'Lower cut_i 8→0 (LNA lo, cut_q=8): stops @ 0'),
        ('#2563eb', 'none', 'Raise cut_q 8→20 (Ext-LNA, cut_i=8): 0° @ ~9.6'),
    ]
    for idx, (col, dash, lbl) in enumerate(b_leg):
        ly = 167.5 + idx * 11.5
        da = '' if dash == 'none' else f' stroke-dasharray="{dash}"'
        svg.append(f'  <line x1="418" y1="{ly:.1f}" x2="432" y2="{ly:.1f}" stroke="{col}" stroke-width="2.1"{da}/>')
        svg.append(f'  <text x="436" y="{ly + 2.3:.1f}" class="leg">{html.escape(lbl)}</text>')

    # Bottom caption strip
    svg.append('  <text x="356" y="244" text-anchor="middle" class="tick">Source: 53-case 3D physical RAIL_rf_rx + Magic 8.3.678 R+C SPICE audit (docs/reviews/evidence/provenance_v12_v13/v12_normal_rx_iq_skew_and_cal.json)</text>')
    svg.append('</svg>')
    return '\n'.join(svg)


def build_host_follow_svg() -> str:
    """Clean architecture SVG comparing both pt_rf host-follow clock paths (ring_l D-HF vs ring_c host_follow=5)."""
    return """<svg viewBox="0 0 712 156" width="100%" xmlns="http://www.w3.org/2000/svg" style="background:#ffffff; border:1px solid #cbd5e1; border-radius:6px; margin:5px 0 8px 0;">
  <style>
    .b-hdr      { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 8.4px; font-weight: 800; fill: #0f172a; }
    .b-hdr-navy { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 8.4px; font-weight: 800; fill: #1e3a8a; }
    .b-hdr-teal { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 8.4px; font-weight: 800; fill: #115e59; }
    .b-txt      { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 7.4px; fill: #334155; }
    .b-mono     { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 7.1px; fill: #0f172a; }
    .b-tag-g    { font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; font-size: 7.3px; font-weight: 700; fill: #15803d; }
  </style>
  <!-- Input Pad & ring_ref Mux -->
  <rect x="12" y="50" width="104" height="56" rx="5" fill="#eff6ff" stroke="#2563eb" stroke-width="1.2"/>
  <text x="64" y="67" text-anchor="middle" class="b-hdr">H2D_CLK Pad</text>
  <text x="64" y="80" text-anchor="middle" class="b-mono">ring_ref = 3 (h2d)</text>
  <text x="64" y="92" text-anchor="middle" class="b-txt">40 or 156.25 MHz</text>

  <line x1="116" y1="78" x2="144" y2="78" stroke="#475569" stroke-width="1.4"/>
  <line x1="144" y1="40" x2="144" y2="116" stroke="#475569" stroke-width="1.4"/>
  <line x1="144" y1="40" x2="168" y2="40" stroke="#1d4ed8" stroke-width="1.4"/>
  <line x1="144" y1="116" x2="168" y2="116" stroke="#0f766e" stroke-width="1.4"/>

  <!-- Top Path: ring_l (D-HF Baseline) -->
  <rect x="168" y="12" width="276" height="56" rx="5" fill="#f8fafc" stroke="#1d4ed8" stroke-width="1.2"/>
  <text x="178" y="27" class="b-hdr-navy">Path 1 — TX-Ring Host-Follow (D-HF, sequence.py)</text>
  <text x="178" y="40" class="b-mono">Xpll_tx = ring_l (pt_pll_ring_core r9d, 0xAA)</text>
  <text x="178" y="52" class="b-txt">• HOLD tied to VSS · <tspan font-weight="700">No pt_vfloor cell</tspan> · ~20 µA PFD + CP</text>
  <text x="178" y="62" class="b-tag-g">→ Keep ring_l.config.band = 1 across FF / TT / SS</text>

  <line x1="444" y1="40" x2="472" y2="40" stroke="#1d4ed8" stroke-width="1.4"/>
  <rect x="472" y="14" width="228" height="52" rx="5" fill="#f0fdf4" stroke="#16a34a" stroke-width="1.1"/>
  <text x="481" y="29" class="b-hdr">host_prescale → HOST_CLK</text>
  <text x="481" y="42" class="b-mono">host_clk = 1 (internal_pll)</text>
  <text x="481" y="55" class="b-txt">625 MHz (4×156.25M) or 640 MHz (16×40M)</text>

  <!-- Bottom Path: ring_c (host_follow mux code 5) -->
  <rect x="168" y="88" width="276" height="56" rx="5" fill="#f8fafc" stroke="#0f766e" stroke-width="1.2"/>
  <text x="178" y="103" class="b-hdr-teal">Path 2 — External-LO Host-Follow Mux (P3-3 / D2)</text>
  <text x="178" y="116" class="b-mono">Xpll_cdr = ring_c (pt_pll_ring v11, 0xAB)</text>
  <text x="178" y="128" class="b-txt">• Rule 53: <tspan font-weight="700">line_pll = 1</tspan> (pfd_mode=1, HOLD=0, ~20 µA PFD+CP)</text>
  <text x="178" y="138" class="b-tag-g">→ Keep ring_c.config.band = 1 across FF / TT / SS</text>

  <line x1="444" y1="116" x2="472" y2="116" stroke="#0f766e" stroke-width="1.4"/>
  <rect x="472" y="90" width="228" height="52" rx="5" fill="#f0fdf4" stroke="#16a34a" stroke-width="1.1"/>
  <text x="481" y="105" class="b-hdr">prescale_hf → HOST_CLK / CONV_CLK</text>
  <text x="481" y="118" class="b-mono">host_clk = 5 / conv_sample = 5 (host_follow)</text>
  <text x="481" y="131" class="b-txt">band=0 saturates @ 599.2 MHz SS (&lt; 640 MHz req!)</text>
</svg>"""


def build_html() -> str:
    sp = load_spice_map()
    iq_svg = build_iq_svg(sp)
    hf_svg = build_host_follow_svg()

    def srow(label: str, mode_note: str, nom_tag: str, max_tag: str, badge: str = '') -> str:
        rn = sp[nom_tag]
        rm = sp[max_tag]
        sn = rn['phase_skew_deg_by_freq']
        sm = rm['phase_skew_deg_by_freq']
        gn = rn['gain_5MHz_i_q_dB']
        gm = rm['gain_5MHz_i_q_dB']
        return f"""    <tr>
      <td><strong>{label}</strong>{(' ' + badge) if badge else ''}<br><span style="color:#475569; font-size:7.1pt;">{mode_note}</span></td>
      <td><code>{rn['i_total_5macros_mA']:.2f}</code> / <code>{rm['i_total_5macros_mA']:.2f} mA</code></td>
      <td><code>{rn['headroom_V']['bbfilter_i']:.2f}/{rn['headroom_V']['bbfilter_q']:.2f} V</code><br><code>{rm['headroom_V']['bbfilter_i']:.2f}/{rm['headroom_V']['bbfilter_q']:.2f} V</code></td>
      <td><code>{gn[0]:+.1f}/{gn[1]:+.1f} dB</code><br><code>{gm[0]:+.1f}/{gm[1]:+.1f} dB</code></td>
      <td><strong><code>{sn['1MHz']:+.1f}° / {sn['5MHz']:+.1f}° / {sn['8.5MHz']:+.1f}°</code></strong></td>
      <td><strong><code>{sm['1MHz']:+.1f}° / {sm['5MHz']:+.1f}° / {sm['8.5MHz']:+.1f}°</code></strong></td>
    </tr>"""

    rx_rows = '\n'.join([
        srow('Max Load — TT 3.30 V / 27 °C', 'lna=2, lo=0, hib=1 (2.4G R5: -40..-44 dB!)',
             'rx_max_rx_full_lna_hib1_cut8_nom_tlef_tt_3.3V_27C',
             'rx_max_rx_full_lna_hib1_cut8_max_tlef_tt_3.3V_27C',
             '<span class="badge badge-red">RF Starved</span>'),
        srow('Max Load — SS 3.15 V / 85 °C', 'lna=2, lo=0, hib=1 (collapsed @ max_tlef)',
             'rx_max_rx_full_lna_hib1_cut8_nom_tlef_ss_3.15V_85C',
             'rx_max_rx_full_lna_hib1_cut8_max_tlef_ss_3.15V_85C',
             '<span class="badge badge-red">Collapsed</span>'),
        srow('Max Load — SS 3.50 V / 85 °C Trim', 'lna=2, lo=0, hib=1 (+350 mV board trim)',
             'rx_max_rx_full_lna_hib1_cut8_nom_tlef_ss_3.5V_85C',
             'rx_max_rx_full_lna_hib1_cut8_max_tlef_ss_3.5V_85C',
             '<span class="badge badge-amber">High Droop</span>'),
        srow('Reduced On-Chip LNA — TT 3.30 V', 'lna=2, lna.bias.lo=1, tia_hib=0',
             'rx_reduced_rx_lnalo1_hib0_cut8_nom_tlef_tt_3.3V_27C',
             'rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_tt_3.3V_27C',
             '<span class="badge badge-amber">Calibratable</span>'),
        srow('Reduced On-Chip LNA — SS 3.15 V', 'lna=2, lna.bias.lo=1, tia_hib=0 (needs 3.5V @ max)',
             'rx_reduced_rx_lnalo1_hib0_cut8_nom_tlef_ss_3.15V_85C',
             'rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_ss_3.15V_85C',
             '<span class="badge badge-red">SS 3.15V Limit</span>'),
        srow('Reduced On-Chip LNA — SS 3.50 V Trim', 'lna=2, lna.bias.lo=1, tia_hib=0',
             'rx_reduced_rx_lnalo1_hib0_cut8_nom_tlef_ss_3.5V_85C',
             'rx_reduced_rx_lnalo1_hib0_cut8_max_tlef_ss_3.5V_85C',
             '<span class="badge badge-amber">Calibratable</span>'),
        srow('Nominal Bring-Up (Ext-LNA B5) — TT 3.30 V', 'lna=0, rf_rx_bypass.lna=1, tia_hib=0',
             'rx_ext_lna_byp_hib0_cut8_nom_tlef_tt_3.3V_27C',
             'rx_ext_lna_byp_hib0_cut8_max_tlef_tt_3.3V_27C',
             '<span class="badge badge-green">Recommended</span>'),
        srow('Nominal Bring-Up (Ext-LNA B5) — SS 3.15 V', 'lna=0, rf_rx_bypass.lna=1, tia_hib=0',
             'rx_ext_lna_byp_hib0_cut8_nom_tlef_ss_3.15V_85C',
             'rx_ext_lna_byp_hib0_cut8_max_tlef_ss_3.15V_85C',
             '<span class="badge badge-blue">Healthy Gain</span>'),
        srow('Nominal Bring-Up (Ext-LNA B5) — SS 3.50 V', 'lna=0, rf_rx_bypass.lna=1, tia_hib=0',
             'rx_ext_lna_byp_hib0_cut8_nom_tlef_ss_3.5V_85C',
             'rx_ext_lna_byp_hib0_cut8_max_tlef_ss_3.5V_85C',
             '<span class="badge badge-green">Recommended</span>'),
        srow('Ext-LNA + Biquad Bypass — TT 3.30 V', 'lna=0, byp.lna=1, byp.rxfilter=1 (1-pole PGA)',
             'rx_ext_lna_byp_s23_cut8_nom_tlef_tt_3.3V_27C',
             'rx_ext_lna_byp_s23_cut8_max_tlef_tt_3.3V_27C',
             '<span class="badge badge-green">Lowest Skew</span>'),
        srow('Ext-LNA + Biquad Bypass — SS 3.15 V', 'lna=0, byp.lna=1, byp.rxfilter=1 (1-pole PGA)',
             'rx_ext_lna_byp_s23_cut8_nom_tlef_ss_3.15V_85C',
             'rx_ext_lna_byp_s23_cut8_max_tlef_ss_3.15V_85C',
             '<span class="badge badge-green">Lowest Skew</span>'),
    ])

    v14_tt = sp['v14_negctrl_max_rx_cut8_max_tlef_tt_3.3V_27C']
    v14_ss = sp['v14_negctrl_max_rx_cut8_max_tlef_ss_3.15V_85C']

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Svalbard GF180MCU (G803) — Follow-Up Provenance Publication, Normal-RX I/Q Skew &amp; CDR Bring-Up Report</title>
<style>
  @page {{
    size: letter;
    margin: 0.54in 0.56in 0.60in 0.56in;
    @top-left {{
      content: "SVALBARD GF180MCU (SHUTTLE G803) — FOLLOW-UP PROVENANCE, RX I/Q SKEW & CDR BRING-UP";
      font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
      font-size: 7.0pt;
      font-weight: 600;
      letter-spacing: 0.03em;
      color: #64748b;
    }}
    @top-right {{
      content: "2AMLogic / gf180-svalbard  ·  PR #43 (ee7325e3)";
      font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
      font-size: 7.0pt;
      color: #64748b;
    }}
    @bottom-left {{
      content: "Prepared for Kevin (deepai-org/svalbard)  ·  2026-12-19";
      font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
      font-size: 7.0pt;
      color: #64748b;
    }}
    @bottom-right {{
      content: "Page " counter(page) " of " counter(pages);
      font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
      font-size: 7.0pt;
      font-weight: 600;
      color: #475569;
    }}
  }}

  @page :first {{
    @top-left {{ content: none; }}
    @top-right {{ content: none; }}
  }}

  * {{
    box-sizing: border-box;
  }}

  body {{
    font-family: -apple-system, "Helvetica Neue", Arial, sans-serif;
    font-size: 8.85pt;
    line-height: 1.38;
    color: #1e293b;
    margin: 0;
    padding: 0;
  }}

  .hero {{
    background: linear-gradient(135deg, #0f172a 0%, #1e3a5f 100%);
    color: #f8fafc;
    padding: 15px 19px;
    border-radius: 8px;
    margin-bottom: 10px;
  }}

  .hero-kicker {{
    font-size: 7.6pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: #93c5fd;
    margin-bottom: 4px;
  }}

  .hero h1 {{
    font-size: 14.8pt;
    font-weight: 800;
    margin: 0 0 5px 0;
    line-height: 1.18;
    color: #ffffff;
  }}

  .hero-sub {{
    font-size: 8.7pt;
    color: #cbd5e1;
    margin: 0;
    line-height: 1.35;
  }}

  .meta-strip {{
    display: table;
    width: 100%;
    background: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    margin-bottom: 11px;
    padding: 6px 9px;
    font-size: 7.8pt;
  }}

  .meta-cell {{
    display: table-cell;
    width: 25%;
    vertical-align: top;
    padding: 0 6px;
    border-right: 1px solid #cbd5e1;
  }}

  .meta-cell:last-child {{
    border-right: none;
  }}

  .meta-label {{
    font-size: 6.8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #64748b;
  }}

  .meta-val {{
    font-weight: 700;
    color: #0f172a;
    margin-top: 1px;
  }}

  h2 {{
    font-size: 11.3pt;
    font-weight: 800;
    color: #0f172a;
    border-bottom: 2px solid #1d4ed8;
    padding-bottom: 3px;
    margin: 13px 0 6px 0;
    page-break-after: avoid;
  }}

  h3 {{
    font-size: 9.6pt;
    font-weight: 700;
    color: #1e3a8a;
    margin: 8px 0 4px 0;
    page-break-after: avoid;
  }}

  p {{
    margin: 0 0 5.5px 0;
  }}

  ul, ol {{
    margin: 3px 0 6.5px 0;
    padding-left: 17px;
  }}

  li {{
    margin-bottom: 3px;
  }}

  a {{
    color: #1d4ed8;
    text-decoration: none;
    font-weight: 600;
  }}

  code {{
    font-family: "SF Mono", Menlo, Consolas, monospace;
    font-size: 7.7pt;
    background: #f1f5f9;
    color: #0f172a;
    padding: 1px 3px;
    border-radius: 3px;
  }}

  .hero code, th code {{
    background: rgba(255, 255, 255, 0.16);
    color: #ffffff;
  }}

  pre {{
    font-family: "SF Mono", Menlo, Consolas, monospace;
    font-size: 7.1pt;
    line-height: 1.30;
    background: #0f172a;
    color: #e2e8f0;
    padding: 7px 10px;
    border-radius: 6px;
    margin: 5px 0 8px 0;
    white-space: pre-wrap;
    word-break: break-all;
    page-break-inside: avoid;
  }}

  .q-box {{
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-left: 4px solid #475569;
    border-radius: 0 6px 6px 0;
    padding: 5.5px 9px;
    margin: 4px 0 8px 0;
    font-size: 8.2pt;
    color: #334155;
    font-style: italic;
    page-break-inside: avoid;
  }}

  .callout {{
    border-left: 4px solid #2563eb;
    background: #eff6ff;
    padding: 6.5px 10px;
    border-radius: 0 6px 6px 0;
    margin: 6px 0 9px 0;
    page-break-inside: avoid;
  }}

  .callout-green {{
    border-left-color: #16a34a;
    background: #f0fdf4;
  }}

  .callout-amber {{
    border-left-color: #d97706;
    background: #fffbeb;
  }}

  .callout-red {{
    border-left-color: #dc2626;
    background: #fef2f2;
  }}

  .callout-title {{
    font-weight: 800;
    font-size: 8.7pt;
    color: #0f172a;
    margin-bottom: 2px;
  }}

  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 5px 0 9px 0;
    font-size: 7.7pt;
    line-height: 1.26;
  }}

  table.compact {{
    font-size: 7.2pt;
    line-height: 1.22;
  }}

  th {{
    background: #0f172a;
    color: #ffffff;
    font-weight: 700;
    text-align: left;
    padding: 4px 5.5px;
    border: 1px solid #0f172a;
  }}

  td {{
    padding: 4px 5.5px;
    border: 1px solid #cbd5e1;
    vertical-align: top;
  }}

  tr:nth-child(even) td {{
    background: #f8fafc;
  }}

  tr {{
    page-break-inside: avoid;
  }}

  .mono {{
    font-family: "SF Mono", Menlo, Consolas, monospace;
    font-size: 7.0pt;
    word-break: break-all;
  }}

  .badge {{
    display: inline-block;
    padding: 1px 5px;
    border-radius: 10px;
    font-size: 6.8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }}

  .badge-green {{
    background: #dcfce7;
    color: #166534;
    border: 1px solid #86efac;
  }}

  .badge-blue {{
    background: #dbeafe;
    color: #1e40af;
    border: 1px solid #93c5fd;
  }}

  .badge-amber {{
    background: #fef3c7;
    color: #92400e;
    border: 1px solid #fcd34d;
  }}

  .badge-red {{
    background: #fee2e2;
    color: #991b1b;
    border: 1px solid #fca5a5;
  }}

  .two-col {{
    display: table;
    width: 100%;
    table-layout: fixed;
    margin: 5px 0 8px 0;
  }}

  .col {{
    display: table-cell;
    width: 50%;
    vertical-align: top;
  }}

  .col-left {{
    padding-right: 5px;
  }}

  .col-right {{
    padding-left: 5px;
  }}

  .card {{
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 7px 9px;
    background: #ffffff;
    page-break-inside: avoid;
  }}

  .card h3 {{
    margin-top: 0;
  }}

  .page-break {{
    page-break-before: always;
  }}
</style>
</head>
<body>

<div class="hero">
  <div class="hero-kicker">Shuttle G803 Follow-Up Engineering Report &amp; Release Ledger · 2026-12-19</div>
  <h1>Svalbard GF180MCU — Follow-Up Responses &amp; Published Artifacts (<code>pt_rf-v12</code> &amp; <code>pt_wired-v13</code>)</h1>
  <p class="hero-sub">
    Complete publication ledger for <code>main</code> (PR #43, <code>ee7325e3</code>) and GitHub Releases, updated <code>CNV-09</code> errata,
    53-case 3D physical-rail normal-RX I/Q skew &amp; <code>bbfilter.trim.cut</code> calibration SPICE audit, and <code>select_cdr_band()</code> bring-up implementation.
  </p>
</div>

<div class="meta-strip">
  <div class="meta-cell">
    <div class="meta-label">Merged Commit &amp; PR</div>
    <div class="meta-val"><a href="https://github.com/2AMLogic/gf180-svalbard/pull/43">PR #43</a> → <code>main</code> @ <code>ee7325e3</code><br>(branch commit <code>c5bba3b4</code>)</div>
  </div>
  <div class="meta-cell">
    <div class="meta-label">Updated GitHub Releases</div>
    <div class="meta-val"><a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12"><code>pt_rf-v12</code></a> (40 assets)<br><a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13"><code>pt_wired-v13</code></a> (40 assets)</div>
  </div>
  <div class="meta-cell">
    <div class="meta-label">Fabbed G803 Silicon</div>
    <div class="meta-val"><code>pt_rf-v12</code>: <code>ba307cff…</code> (#1125)<br><code>pt_wired-v13</code>: <code>083f6b1d…</code> (#1127)</div>
  </div>
  <div class="meta-cell">
    <div class="meta-label">Verification Evidence</div>
    <div class="meta-val">53 3D-Rail RX SPICE Runs<br>117/117 Unit Tests + RTL PASS</div>
  </div>
</div>

<h2>Executive Summary — Rapid Answers to Follow-Up Items 1–4</h2>

<table>
  <thead>
    <tr>
      <th style="width: 19%;">Follow-Up Item</th>
      <th style="width: 17%;">Status</th>
      <th style="width: 64%;">Action Taken &amp; Technical Summary</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>1. Publish Staged Files</strong><br><code>manifest.json</code>, <code>run_meta.tar.gz</code>, <code>routed.def</code>, 3 scripts</td>
      <td><span class="badge badge-green">Published &amp; Live</span><br>Committed + uploaded to both releases</td>
      <td>All 9 provenance files are committed on <code>main</code> (<a href="https://github.com/2AMLogic/gf180-svalbard/pull/43">PR #43</a>, <code>ee7325e3</code>) <strong>and</strong> uploaded as release assets on <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12"><code>pt_rf-v12</code></a> and <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13"><code>pt_wired-v13</code></a> with exact SHA-256 parity (<code>08a7af5f…</code> / <code>39e46ed7…</code> manifests, <code>1d349656…</code> / <code>82b63ea6…</code> run_meta, <code>7de6a920…</code> / <code>b0fad6a0…</code> routed.def, plus the 3 regeneration scripts). Both release <code>SHA256SUMS</code> files were updated and verified 40/40.</td>
    </tr>
    <tr>
      <td><strong>2. Correct <code>CNV-09</code> Errata</strong><br><code>ERRATA.md</code> asset &amp; repo</td>
      <td><span class="badge badge-green">Updated Both</span><br><code>sha256: 31487e3e…</code></td>
      <td>Updated <code>docs/reviews/evidence/v12_rf_release/ERRATA.md</code> (summary line 7 &amp; table row line 282) on <code>main</code> and clobbered the <code>ERRATA.md</code> asset on <code>pt_rf-v12</code>: changed <code>FIXED</code> → <strong><code>partly fixed (works at TT)</code></strong> and documented both as-routed root causes: (1) SS <code>40 MS/s</code> <code>3.15 V</code> ADC speed limit (passes at <code>20 MS/s</code> or <code>3.50 V</code> trim); (2) max-load <code>RAIL_rf_rx</code> droop causing <code>16–24°</code> I/Q phase skew.</td>
    </tr>
    <tr>
      <td><strong>3. Normal-RX I/Q Skew</strong><br>Expected error, cal range &amp; bring-up registers</td>
      <td><span class="badge badge-amber">Quantified in SPICE</span><br>53-run 3D-rail audit committed</td>
      <td>At full default RX load (<code>lna.state=2, lo=0, tia_hib=1</code>), shared <code>RAIL_rf_rx</code> droop starves total current from <code>37.2 → 20.1–23.1 mA</code> (collapsing 2.4 GHz RF gain by <code>-40..-44 dB</code>; skew <code>+8.8°</code> TT nom / <code>+29.7°</code> TT max / <code>+21.9°..+84.3°</code> SS <code>3.15 V</code> at 5 MHz). Using carrier external LNA B5 (<code>lna.state=0, rf_rx_bypass.lna=1, tia_hib=0</code>) drops rail current to <code>10.7–12.8 mA</code>, restores <code>+25..28 dB</code> gain, and cuts 5 MHz skew to <strong><code>+4.2°</code> (TT nom) / <code>+9.2°</code> (TT max) / <code>+8.0°..+18.2°</code> (SS <code>3.15 V</code>) / <code>+4.5°..+9.6°</code> (SS <code>3.50 V</code>)</strong>. On-chip <code>bbfilter_q.trim.cut</code> (<code>8 → 10..12</code>, range <code>0..127</code>) nulls <code>+22.1° → +0.07°</code> across the passband (whereas lowering <code>cut_i</code> hits code <code>0</code> at <code>-19.5°</code>); scalar FPGA <code>2×2</code> handles <code>16–24°</code> narrowband (~1–1.5 MHz BW) without range limit.</td>
    </tr>
    <tr>
      <td><strong>4. CDR Band in Bring-Up Tool &amp; <code>pt_rf</code> Host-Follow</strong></td>
      <td><span class="badge badge-green">Implemented &amp; Tested</span><br>117/117 unit tests + RTL PASS</td>
      <td>PR #36 did not set <code>ring_c.config.band</code>. Added <code>select_cdr_band()</code> to <code>tools/bringup/v11_v12_bringup.py</code> with 19-case §5.3 matrix tests + 6 guardrail tests. On <code>pt_rf</code>, baseline <code>D-HF</code> uses <strong><code>ring_l</code></strong> (<code>pt_pll_ring_core</code>, <code>HOLD=VSS</code>, no <code>pt_vfloor</code>) while external-LO <code>host_follow=5</code> uses <strong><code>ring_c</code></strong> with rule-53 <code>line_pll=1</code> (<code>HOLD=0</code>, ~20 µA PFD+CP); <strong>neither uses the <code>band=0</code> rule</strong> — keep <code>band=1</code> across FF/TT/SS on both.</td>
    </tr>
  </tbody>
</table>

<h2>1. Published Provenance Files &amp; Release Ledger (Item 1)</h2>

<div class="q-box">
  “1. Please publish the staged files. The PDF says these are staged, but the pt_rf-v12 and pt_wired-v13 releases still only have the Dec 17 assets, and main hasn't moved since Dec 17 10:06. Could you upload them to the two releases, or commit them?
  — chip/manifest.json (08a7af5f…, 39e46ed7…), run_meta.tar.gz (1d349656…, 82b63ea6…), rebuild_unfilled_from_v11.py, reconstruct_routed_def.py, regenerate_filled_gds.sh”
</div>

<p>
  Done in both places: committed to <code>main</code> in <a href="https://github.com/2AMLogic/gf180-svalbard/pull/43">PR #43</a>
  (merge commit <a href="https://github.com/2AMLogic/gf180-svalbard/commit/ee7325e3"><code>ee7325e3</code></a>) <strong>and</strong> uploaded directly to the
  <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12"><code>pt_rf-v12</code></a> and
  <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13"><code>pt_wired-v13</code></a> GitHub Releases (along with both <code>route/routed.def</code> files and refreshed 40-entry release <code>SHA256SUMS</code> manifests).
</p>

<table class="compact">
  <thead>
    <tr>
      <th style="width: 21%;">Artifact</th>
      <th style="width: 14%;">Release Tag(s)</th>
      <th style="width: 33%;">Committed Path on <code>main</code> (<code>ee7325e3</code>)</th>
      <th style="width: 32%;">Verified SHA-256 Digest</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><code>manifest.json</code> (RF)</td>
      <td><code>pt_rf-v12</code></td>
      <td class="mono">docs/reviews/evidence/v12_rf_release/chip/manifest.json</td>
      <td class="mono">08a7af5f8fc6f47b155a01cee02e3bfcc90b5ab14ff21777689a9dd737fd9f1e</td>
    </tr>
    <tr>
      <td><code>manifest.json</code> (Wired)</td>
      <td><code>pt_wired-v13</code></td>
      <td class="mono">docs/reviews/evidence/v13_wired_release/chip/manifest.json</td>
      <td class="mono">39e46ed7b81f0bf063ff2122bab75b99366f0f263972a754b8343515de8ba636</td>
    </tr>
    <tr>
      <td><code>run_meta.tar.gz</code> (RF)</td>
      <td><code>pt_rf-v12</code></td>
      <td class="mono">docs/reviews/evidence/v12_rf_release/run_meta.tar.gz</td>
      <td class="mono">1d34965646ef7d32d067211cf65d8c488c06fbe43192f688dbdeffb7a716bd41</td>
    </tr>
    <tr>
      <td><code>run_meta.tar.gz</code> (Wired)</td>
      <td><code>pt_wired-v13</code></td>
      <td class="mono">docs/reviews/evidence/v13_wired_release/run_meta.tar.gz</td>
      <td class="mono">82b63ea622a45098fb30f99b650e89fc3ac002fb0ba0e9484b3a5f029269ccf0</td>
    </tr>
    <tr>
      <td><code>routed.def</code> (RF)</td>
      <td><code>pt_rf-v12</code></td>
      <td class="mono">docs/reviews/evidence/v12_rf_release/route/routed.def</td>
      <td class="mono">7de6a92082175b10971d2442a080213d111af5d4bc71cf50f646d97c8b9d77ec</td>
    </tr>
    <tr>
      <td><code>routed.def</code> (Wired)</td>
      <td><code>pt_wired-v13</code></td>
      <td class="mono">docs/reviews/evidence/v13_wired_release/route/routed.def</td>
      <td class="mono">b0fad6a041bc3a6995842c000c44b24773fde2904c728c39f809aeb66317faa3</td>
    </tr>
    <tr>
      <td><code>rebuild_unfilled_from_v11.py</code></td>
      <td>Both releases</td>
      <td class="mono">docs/reviews/evidence/provenance_v12_v13/scripts/rebuild_unfilled_from_v11.py</td>
      <td class="mono">accdc663788e11341c4484b1c368e9934cfd0b24d46ef096fbd1010112391627</td>
    </tr>
    <tr>
      <td><code>reconstruct_routed_def.py</code></td>
      <td>Both releases</td>
      <td class="mono">docs/reviews/evidence/provenance_v12_v13/scripts/reconstruct_routed_def.py</td>
      <td class="mono">c52004d3185cfd45325f9149e489e8ff32070fe38b273d3a63fd83884c265f4b</td>
    </tr>
    <tr>
      <td><code>regenerate_filled_gds.sh</code></td>
      <td>Both releases</td>
      <td class="mono">docs/reviews/evidence/provenance_v12_v13/scripts/regenerate_filled_gds.sh</td>
      <td class="mono">32e1770c643c6d5513db3e093277f307d7acc29dc1810584d9ee0de5efe68b57</td>
    </tr>
    <tr>
      <td><code>ERRATA.md</code> (RF updated)</td>
      <td><code>pt_rf-v12</code></td>
      <td class="mono">docs/reviews/evidence/v12_rf_release/ERRATA.md</td>
      <td class="mono">31487e3e279ddbb4a56521e4245a0522266c01940d37b7342f6ec2a847bc868d</td>
    </tr>
    <tr>
      <td>Release <code>SHA256SUMS</code></td>
      <td><code>pt_rf-v12</code> / <code>pt_wired-v13</code></td>
      <td class="mono">docs/reviews/evidence/{{v12_rf,v13_wired}}_release/SHA256SUMS</td>
      <td class="mono">RF rel: f7df0a22c07dfb4f… · Wired rel: 52274074dc542e73…</td>
    </tr>
  </tbody>
</table>

<pre># Verify live GitHub Release assets (40 entries per release) or committed git tree (main @ ee7325e3):
gh release download pt_rf-v12    --repo 2AMLogic/gf180-svalbard -D /tmp/pt_rf_v12    &amp;&amp; (cd /tmp/pt_rf_v12    &amp;&amp; shasum -a 256 -c SHA256SUMS)
gh release download pt_wired-v13 --repo 2AMLogic/gf180-svalbard -D /tmp/pt_wired_v13 &amp;&amp; (cd /tmp/pt_wired_v13 &amp;&amp; shasum -a 256 -c SHA256SUMS)</pre>

<h2>2. Corrected <code>CNV-09</code> Entry in Release Errata (Item 2)</h2>

<div class="q-box">
  “2. Please correct the CNV-09 entry in the release errata. In the pt_rf-v12 ERRATA.md asset and in docs/reviews/evidence/v12_rf_release/ERRATA.md, please change "FIXED" to "partly fixed (works at TT)". Also add the two root causes:
  — At SS, the ADC is too slow at 40 MS/s and 3.15 V. It passes at 20 MS/s or with the 3.50 V trim.
  — Under max load, droop on RAIL_rf_rx causes 16–24° of I/Q phase skew.”
</div>

<p>
  Both locations in <code>docs/reviews/evidence/v12_rf_release/ERRATA.md</code> (the bring-up summary at line 7 and the <code>CNV-09</code> risk-register table entry at line 282) and the <code>pt_rf-v12</code> GitHub Release <code>ERRATA.md</code> asset (<code>31487e3e279ddbb4a56521e4245a0522266c01940d37b7342f6ec2a847bc868d</code>) now read:
</p>

<div class="callout callout-amber">
  <div class="callout-title">Committed &amp; Uploaded <code>ERRATA.md</code> Summary Text (Line 7)</div>
  <p style="margin-bottom:0;">
    <strong><code>CNV-09</code> R3 converter self-test loopback — partly fixed (works at TT) (<code>pt_bbfilter_i</code> <code>157c1044</code>, <code>pt_bbfilter_q</code> <code>6a613b53</code>).</strong>
    <code>pt_rf</code> v12 swaps only <code>pt_bbfilter_i</code> and <code>pt_bbfilter_q</code> into the signed v11 stream (unfilled stream <code>841d0635</code>), adding six static CMOS decode gates (<code>+0.000 mA</code> current delta, <code>0.00 mV</code> IR-drop delta, <code>0</code> M4/M5 XOR) so <code>R3</code> (<code>dir_tx=1, rx_direct=1</code>) routes <code>DAC -&gt; BBF -&gt; SAR ADC</code> (<code>0.00021 -&gt; 1.00319 V/V</code> block-level transfer) and passes full as-routed loopback checks at nominal TT (<code>3.30 V / 27 °C</code>, <code>40 MS/s</code>). Two pre-existing chip/converter limits remain on as-routed <code>pt_rf</code> v12 (<code>docs/reviews/evidence/v12_rf_verification/cnv09_only_as_routed_rail_r3.json</code>):
    <strong>(1)</strong> at SS, the ADC (<code>pt_adc_{{i,q}}</code> on <code>RAIL_conv</code>) is too slow at <code>40 MS/s</code> and <code>3.15 V</code> (it passes at <code>20 MS/s</code> or with the <code>3.50 V</code> slow-die trim); and
    <strong>(2)</strong> under max load (<code>max_tlef</code>), asymmetric droop on the unstrapped <code>1.0 µm</code> <code>RAIL_rf_rx</code> route (<code>134.6 Ω</code> / <code>958 mV</code> drop to <code>pt_bbfilter_i</code> vs <code>99.8 Ω</code> / <code>790 mV</code> drop to <code>pt_bbfilter_q</code>) causes <code>16–24°</code> of I/Q phase skew.
  </p>
</div>

<h2>3. Normal-RX <code>RAIL_rf_rx</code> Droop, I/Q Skew &amp; Calibration on <code>pt_rf-v12</code> (Item 3)</h2>

<div class="q-box">
  “3. The I/Q phase skew affects normal RX on the fabbed chip. Since the skew comes from RAIL_rf_rx droop, it applies to ordinary receive too, not only the loopback.
  — What I/Q phase error do you expect on v12 at nominal load and at max load, at TT and SS?
  — Can the existing calibration correct 16–24°, or is there a range limit?
  — Which register settings reduce the load and the droop at bring-up?”
</div>

<h3>3.1 Physical Mechanism &amp; Critical Full-Load Gain-Starvation Finding</h3>

<p>
  On <code>pt_rf-v12</code> (<code>0 DBU</code> top-routing diff vs. <code>pt_rf-v11</code>), <code>RAIL_rf_rx</code> is a single unstrapped <code>1.00 µm</code> <code>NONDEFAULTRULE WIDE</code> tree feeding all five active RX macros from <code>isw_rf</code>: <code>pt_lna</code> (<code>85.7 / 99.8 Ω</code> nom/max), <code>pt_bbfilter_q</code> (<code>86.2 / 100.3 Ω</code>), <code>pt_rxmix_q</code> (<code>104.2 / 128.0 Ω</code>), <code>pt_rxmix_i</code> (<code>108.0 / 133.4 Ω</code>), and distal <code>pt_bbfilter_i</code> (<code>114.6 / 142.8 Ω</code>), paired with asymmetric <code>0.23 µm</code> M1 ground hooks (<code>VSS__HK235</code> <code>76.8 / 127.9 Ω</code> on <code>rxmix_i</code> vs. <code>VSS__HK236</code> <code>31.7 / 56.2 Ω</code> on <code>rxmix_q</code>; <code>6.7 / 16.5 Ω</code> vs. <code>4.6 / 8.0 Ω</code> on <code>bbfilter_i/q</code>).
</p>

<div class="callout callout-red">
  <div class="callout-title">Critical Distinction — Max-Load Ordinary RX Suffers RF Gain Starvation Before Phase Skew</div>
  <p style="margin-bottom:0;">
    In <code>R3</code> loopback (<code>lna=off, rxmix=off</code>), <code>RAIL_rf_rx</code> only carries <code>~8.1–10.3 mA</code>, leaving <code>2.35 / 2.52 V</code> at <code>bbfilter_i/q</code> (full amplitude, <code>16–24°</code> phase skew). In <strong>ordinary RX at unmitigated default max current</strong> (<code>lna.state=2, lna.bias.lo=0, rf_rx.tia_hib=1</code>, <code>37.17 mA</code> unstarved demand), the shared trunk starves total 5-macro current to <strong><code>23.07 mA</code> (<code>nom_tlef</code>) / <code>20.10 mA</code> (<code>max_tlef</code>)</strong> at TT <code>3.30 V</code>, dropping macro headroom to <code>1.63–2.02 V</code>. In the monolithic <code>110k</code>-element <code>2.405 GHz</code> R5 transient bench (<code>docs/reviews/evidence/v14_rf_verification/final_chip_rf_v14_r3_r5_second_person_rerun.json</code> Part B), this collapses <code>RF → ADC_pin</code> conversion gain by <strong><code>-40 to -44 dB</code></strong> (<code>131.7 / 139.5 mV</code> on strapped <code>v14</code> → <code>1.36 / 1.85 mV</code> <code>nom_tlef</code> [<code>5.9–14.8°</code> skew] and <code>0.84 / 1.10 mV</code> <code>max_tlef</code> [<code>33.1°</code> skew], <code>code = null</code>). <strong>Bring-up must shed LNA/TIA rail load via §3.4 registers first.</strong>
  </p>
</div>

<h3>3.2 Expected Normal-RX I/Q Phase Error Across Load, Metal &amp; PVT Corners (53-Run SPICE Matrix)</h3>

<p>
  Table below summarizes the committed 53-run transistor-level SPICE audit (<code>docs/reviews/evidence/provenance_v12_v13/v12_normal_rx_iq_skew_and_cal.json</code>, reproducible via <code>scripts/verify_v12_normal_rx_iq_skew.py</code>) at hardware reset filter cutoff <code>cut = 8</code> (<code>10.5 MHz</code> nominal Butterworth target; <code>cut = 0</code> wideband rows are also in the JSON). Note that total end-to-end RF I/Q phase error adds the static <code>~3.1–3.7°</code> LO/LNA-feed routing offset (<code>XT-02</code> / <code>TIM-07</code>, measured on strapped <code>pt_rf-v14</code> R5).
</p>

<table class="compact">
  <thead>
    <tr>
      <th style="width: 30%;">Normal-RX Mode &amp; Corner (<code>cut = 8</code>)</th>
      <th style="width: 12%;">5-Macro <code>I_rail</code><br>(nom / max)</th>
      <th style="width: 15%;"><code>Vbbf_i / Vbbf_q</code><br>(top: nom, bot: max)</th>
      <th style="width: 13%;">BB Gain @ 5M<br>(top: nom, bot: max)</th>
      <th style="width: 15%;"><code>nom_tlef</code> Skew<br>(<code>1 / 5 / 8.5 MHz</code>)</th>
      <th style="width: 15%;"><code>max_tlef</code> Skew<br>(<code>1 / 5 / 8.5 MHz</code>)</th>
    </tr>
  </thead>
  <tbody>
{rx_rows}
    <tr>
      <td><strong><code>pt_rf-v14</code> Strapped Negative Ctrl</strong> <span class="badge badge-blue">Control</span><br><span style="color:#475569; font-size:7.1pt;">Full max load (lna=2, lo=0, hib=1), max_tlef TT &amp; SS 3.15V</span></td>
      <td><code>{v14_tt['i_total_5macros_mA']:.2f}</code> (TT)<br><code>{v14_ss['i_total_5macros_mA']:.2f} mA</code> (SS)</td>
      <td><code>{v14_tt['headroom_V']['bbfilter_i']:.2f}/{v14_tt['headroom_V']['bbfilter_q']:.2f} V</code> (TT)<br><code>{v14_ss['headroom_V']['bbfilter_i']:.2f}/{v14_ss['headroom_V']['bbfilter_q']:.2f} V</code> (SS)</td>
      <td><code>+2.1/+2.2 dB</code><br><code>+3.0/+3.1 dB</code></td>
      <td colspan="2" style="text-align:center;"><strong>TT: <code>{v14_tt['phase_skew_deg_by_freq']['1MHz']:+.2f}° / {v14_tt['phase_skew_deg_by_freq']['5MHz']:+.2f}° / {v14_tt['phase_skew_deg_by_freq']['8.5MHz']:+.2f}°</code> · SS 3.15V: <code>{v14_ss['phase_skew_deg_by_freq']['1MHz']:+.2f}° / {v14_ss['phase_skew_deg_by_freq']['5MHz']:+.2f}° / {v14_ss['phase_skew_deg_by_freq']['8.5MHz']:+.2f}°</code></strong></td>
    </tr>
  </tbody>
</table>

{iq_svg}

<h3>3.3 Can Existing Calibration Correct <code>16–24°</code>? Range Limits &amp; Two-Stage Recipe</h3>

<div class="two-col">
  <div class="col col-left">
    <div class="card">
      <h3>1. On-Chip Analog Calibration &amp; Range Limit</h3>
      <ul>
        <li><strong>No on-chip LO phase shifter:</strong> <code>pt_lo_ext</code> has no phase trim (<code>TIM-07</code> open, <code>analog/timing/README.md:386</code>), and <code>pt_digital_macro</code> has no on-chip <code>2×2</code> IQ rotator (<code>HL-05</code>).</li>
        <li><strong>Per-channel BBF cutoff trim (<code>0xA5</code> <code>bbfilter_i.trim.cut</code>, <code>0xA7</code> <code>bbfilter_q.trim.cut</code>, codes <code>0..127</code>, reset <code>8</code>) CAN cancel <code>16–24°</code> across the passband:</strong>
          <ul>
            <li><strong>Downward limit on <code>cut_i</code>:</strong> Because droop lowers <code>bbfilter_i</code>’s pole frequency, widening I (<code>cut_i: 8 → 0</code>) has only <strong>8 LSBs of range</strong> (max <code>-41.5°</code> shift at 5 MHz: <code>+22.06° → +1.00°</code> at <code>cut_i=4</code> → <code>-19.49°</code> hard stop at <code>cut_i=0</code>, where commit rules 39/40 also require <code>qt &gt;= 6</code> for <code>cut &lt;= 1</code>).</li>
            <li><strong>Full upward range on <code>cut_q</code> (recommended):</strong> Slowing Q to match drooped I (<code>cut_q: 8 → 127</code>) has <strong>119 LSBs (<code>&gt; 140°</code>) of upward range</strong>. At <code>max_tlef</code> TT: <strong><code>cut_q = 12</code></strong> nulls <code>reduced_rx_lnalo1</code> skew from <strong><code>+22.06° → +0.07°</code></strong> (<code>-0.43°</code> @ 1 MHz), and <strong><code>cut_q = 9..10</code></strong> nulls <code>ext_lna_byp</code> skew (<code>+9.21° → -2.12°</code> at code 10, ~<code>5.6°/LSB</code>).</li>
          </ul>
        </li>
        <li><strong>Amplitude balance:</strong> <code>bbfilter_{{i,q}}.trim.gain</code> steps in coarse <code>3 dB</code> steps (<code>0..16</code>); residual <code>&lt; 1.5 dB</code> gain mismatch is corrected in FPGA DSP.</li>
      </ul>
    </div>
  </div>
  <div class="col col-right">
    <div class="card">
      <h3>2. Host/FPGA Digital <code>2×2</code> Matrix &amp; Bandwidth Limit</h3>
      <ul>
        <li><strong>Single-tone / narrowband angle range:</strong> A standard host/FPGA <code>2×2</code> Gram-Schmidt de-skew matrix has <strong>no mathematical range limit at <code>16–24°</code></strong> (<code>cos 24° = 0.914</code>, <code>&lt; 0.8 dB</code> noise-figure penalty) and achieves <code>&gt; 35 dB</code> IRR at any single IF tone.</li>
        <li><strong>Wideband frequency-slope limit:</strong> Unlike a frequency-flat LO quadrature error, 5th-order Butterworth droop skew scales approximately linearly with baseband frequency (Δφ(<i>f</i>) ∝ <i>f</i>, e.g. <code>+3.4°</code> @ 1 MHz vs. <code>+22.1°</code> @ 5 MHz in Panel A). A scalar <code>2×2</code> matrix calibrated at 5 MHz leaves <code>&gt; 1°</code> phase error outside a <strong><code>~1–1.5 MHz</code> window</strong> (limiting wideband IRR to ~<code>20–24 dB</code> across a 10–20 MHz Wi-Fi channel).</li>
        <li><strong>Recommended 2-step calibration at bring-up:</strong>
          <ol>
            <li>Step <code>bbfilter_q.trim.cut</code> upward from <code>8</code> (typically <code>9..13</code>) to equalize <i>f</i><sub>3dB,Q</sub> = <i>f</i><sub>3dB,I</sub> and flatten Δφ(<i>f</i>) across the passband.</li>
            <li>Apply the host FPGA <code>2×2</code> scalar matrix (or per-subcarrier pilot equalizer) to remove the remaining frequency-flat <code>~3°</code> LO/feed phase + fine amplitude residual.</li>
          </ol>
        </li>
      </ul>
    </div>
  </div>
</div>

<h3>3.4 Bring-Up Register &amp; Board Settings to Reduce <code>RAIL_rf_rx</code> Load and Droop</h3>

<table class="compact">
  <thead>
    <tr>
      <th style="width: 6%;">Order</th>
      <th style="width: 28%;">Register Field(s) &amp; Address</th>
      <th style="width: 15%;">Reset → Bring-Up</th>
      <th style="width: 15%;">Rail Relief</th>
      <th style="width: 36%;">Physical Effect &amp; Commit-Rule Guardrails</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>1</strong></td>
      <td><code>lna.state.state</code> (<code>0x7A</code>)<br><code>debug.rf_rx_bypass.lna</code> (<code>0x44</code> b0)</td>
      <td><code>0 / 0</code> → <strong><code>0 / 1</code></strong><br>(with ext. LNA B5)</td>
      <td><strong><code>-10 to -17 mA</code></strong><br>(<code>I_lna → 4 µA</code>)</td>
      <td><strong>Largest single droop relief:</strong> removes all on-chip LNA draw from <code>RAIL_rf_rx</code>, lifting <code>Vbbf_i</code> to <code>1.96–2.35 V</code> and restoring full <code>+25..28 dB</code> mixer+BBF conversion gain. Commit rule 5 requires <code>lna.state == 0</code> when <code>rf_rx_bypass.lna == 1</code>.</td>
    </tr>
    <tr>
      <td><strong>2</strong></td>
      <td><code>rf_rx.tia_hib</code> (<code>0x5A</code> b0)</td>
      <td><code>1</code> → <strong><code>0</code></strong></td>
      <td><strong><code>-2.0 to -3.8 mA</code></strong></td>
      <td>Disables the secondary <code>2×</code> high-bias OTA tail in both <code>pt_rxmix_i</code> and <code>pt_rxmix_q</code> TIAs. Always set <code>0</code> on <code>pt_rf-v12</code>.</td>
    </tr>
    <tr>
      <td><strong>3</strong></td>
      <td><code>lna.bias.lo</code> (<code>0xA2</code> b0)</td>
      <td><code>0</code> → <strong><code>1</code></strong><br>(if on-chip LNA used)</td>
      <td><strong><code>-5.2 to -7.0 mA</code></strong><br>(unstarved)</td>
      <td>Switches <code>pt_lna</code> tail mirror to low-bias mode when testing without external LNA B5. Do not leave <code>lna.state=2</code> with <code>lna.bias.lo=0</code>.</td>
    </tr>
    <tr>
      <td><strong>4</strong></td>
      <td><code>debug.rf_bb_bypass.rxfilter</code> (<code>0x46</code> b1)</td>
      <td><code>0</code> → <strong><code>1</code></strong><br>(1-pole diagnostic)</td>
      <td><strong><code>-4.5 to -5.0 mA</code></strong></td>
      <td>Asserts <code>c_bbfilter_byp_s23 = 1</code>, powering down the 4 Tow-Thomas biquad OTAs per channel while keeping Stage-1 PGA active (<code>I_rail = 6.5–7.8 mA</code>, <code>Vbbf = 2.43–2.94 V</code>, skew <code>0.9–3.9°</code> across all corners).</td>
    </tr>
    <tr>
      <td><strong>5</strong></td>
      <td>Board <code>VDD</code> setpoint &amp; <code>clockmux.config.conv_prescale</code></td>
      <td><code>3.30 V</code> → <strong><code>3.50 V</code></strong><br>(or <code>≤ 20 MS/s</code> @ SS)</td>
      <td><strong><code>+200..350 mV</code></strong><br>headroom</td>
      <td><code>sequence.py:trim_choice</code> selects <code>VDD = 3.50 V</code> when <code>S_dig &lt; 0.90</code> (slow SS die), simultaneously recovering <code>RAIL_rf_rx</code> headroom and closing <code>40 MS/s</code> <code>pt_adc_{{i,q}}</code> SAR conversion timing.</td>
    </tr>
    <tr>
      <td><strong>6</strong></td>
      <td><code>bbfilter_q.trim.cut</code> (<code>0xA7</code> b6:0)</td>
      <td><code>8</code> → <strong><code>9..13</code></strong></td>
      <td><code>0 mA</code> (cap bank)</td>
      <td>Matches <code>pt_bbfilter_q</code> cutoff to drooped <code>pt_bbfilter_i</code> (<code>~5.6° / LSB</code> at 5 MHz), flattening passband phase skew to <code>&lt; 1°</code> before FPGA <code>2×2</code> trim.</td>
    </tr>
  </tbody>
</table>

<h2>4. CDR Band Selection in <code>v11_v12_bringup.py</code> &amp; <code>pt_rf</code> Host-Follow (Item 4)</h2>

<div class="q-box">
  “4. Please put the CDR band setting into the bring-up tool. Does tools/bringup/v11_v12_bringup.py (PR #36) already choose ring_c.config.band using your rule (try band 0, check the counter and VCTRL margin, fall back to band 1)? If not, can you add it, with a test for each chip, mode and corner in your §5.3 table? Also, does the pt_rf host-follow mode use ring_c or ring_l, and does the band rule apply there as well?”
</div>

<h3>4.1 <code>select_cdr_band()</code> Implementation &amp; Hardware Guardrails (<code>tools/bringup/v11_v12_bringup.py</code>)</h3>

<p>
  PR #36 did <strong>not</strong> touch <code>ring_c.config.band</code> (it only programmed <code>wrx.loop.freq_source = counter_lock</code> and observed <code>CLK_OBS 14</code>). In <a href="https://github.com/2AMLogic/gf180-svalbard/pull/43">PR #43</a> (<code>ee7325e3</code>), we added <code>select_cdr_band(r, board, target_hz, f_ref, ...)</code> to <code>projects/programmable_transceiver_platform/tools/bringup/v11_v12_bringup.py</code> (lines 489–617) enforcing every register-file and analog guardrail:
</p>

<ul>
  <li><strong>Pre-write <code>pll</code> island check:</strong> Refuses before any SPI transaction if <code>debug.island_power.pll == 0</code>.</li>
  <li><strong><code>pt_wired</code> Data CDR (<code>target_hz &lt;= 625 MHz</code>, <code>line_pll = 0, HOLD = 1</code>):</strong> Stops <code>cdr.state.state</code> before writing <code>ring_c.config.band</code> (<code>update: stopped</code>), tries <code>band = 0</code> first, restarts FLL (<code>wrx.loop.restart</code>) and verifies <code>fll_done &amp;&amp; !fll_lost</code>, measures <code>freq_count_a</code> on <code>cdr_ring_fbck</code> (code 2), then <strong>parks <code>cdr.state.state = warm</code> (1)</strong> before reading <code>VREG</code> (ATB1 code <code>6</code> <code>VREG_TX</code> when regulated, or code <code>9</code> <code>RAIL_pll</code> when <code>rx_bypass=1</code>) and unbuffered <code>CDR_VCTRL</code> (ATB1 code <code>41</code>, respecting <code>DBG-04 (4)</code>), requiring <code>VREG - VCTRL &gt;= 0.40 V</code>. Keeps <code>band = 0</code> when both pass (FF and TT) and automatically falls back to <code>band = 1</code> when either check fails (SS), re-locking FLL if the caller entered with <code>cdr.state == active</code>.</li>
  <li><strong><code>pt_wired</code> High-Rate CDR (<code>target_hz &gt; 625 MHz</code>, <code>3.0–3.24 Gb/s</code>) &amp; <code>pt_rf</code> (<code>line_pll = 1</code>):</strong> Selects and verifies <code>band = 1</code> directly across FF, TT, and SS. On <code>pt_rf</code>, if <code>ring_c.config.band</code> was previously mis-set to <code>0</code> while <code>host_clk == 5</code> or <code>conv_sample == 5</code> (<code>host_follow</code>), <code>select_cdr_band()</code> performs break-before-make consumer deselect → <code>line_pll = 0</code> → <code>band = 1</code> → <code>line_pll = 1</code> → consumer restore so commit rule 53 (<code>0x35</code>) is never tripped.</li>
</ul>

<h3>4.2 Unit-Test Verification Matrix (<code>TestCdrBandSelection</code> — 117/117 Unit Tests + RTL Benches PASS)</h3>

<p>
  <code>TestCdrBandSelection</code> in <code>tools/bringup/tests/test_v11_v12_bringup.py</code> (lines 1305–1552) drives a corner-accurate behavioral board model (<code>CORNER_RING_CURVES</code> from the Full-R+C <code>vf.rc + 65 fF</code> post-layout VCO sweeps) across all 19 entries of the §5.3 matrix plus 6 dedicated guardrail and negative-control tests:
</p>

<table class="compact">
  <thead>
    <tr>
      <th style="width: 24%;">Test / §5.3 Matrix Row</th>
      <th style="width: 22%;">Chips &amp; Mode Exercised</th>
      <th style="width: 24%;">Corners Swept</th>
      <th style="width: 30%;">Verified Outcome &amp; Guardrail Proof</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><code>SECTION_5_3_CASES</code> Row 1<br>(7 subtests)</td>
      <td><code>pt_rf-v11</code>, <code>pt_rf-v12</code><br><code>line_pll</code> (<code>640 MHz</code>, <code>f_ref=40 MHz</code>)</td>
      <td><code>FF 3.35 V</code>, <code>TT 3.30 V</code>,<br><code>SS 3.15 V</code>, <code>SS 3.50 V</code></td>
      <td>Selects <strong><code>band = 1</code></strong> (<code>fallback = False</code>) at every corner; <code>freq_count_a</code> verifies <code>640.0 MHz</code> within <code>±1%</code>.</td>
    </tr>
    <tr>
      <td><code>SECTION_5_3_CASES</code> Row 2<br>(6 subtests)</td>
      <td><code>pt_wired-v11</code>, <code>pt_wired-v13</code><br><code>data_cdr</code> (<code>600 MHz</code>, <code>2.4 Gb/s</code>)</td>
      <td><code>FF 3.35 V</code>, <code>TT 3.30 V</code>,<br><code>SS 3.15 V</code></td>
      <td>Selects <strong><code>band = 0</code></strong> at <code>FF</code> (<code>margin 1.74 V</code>) &amp; <code>TT</code> (<code>margin 1.55 V</code>); falls back to <strong><code>band = 1</code></strong> (<code>fallback = True</code>) at <code>SS 3.15 V</code> (<code>margin 0.92 V</code>).</td>
    </tr>
    <tr>
      <td><code>SECTION_5_3_CASES</code> Row 3<br>(6 subtests)</td>
      <td><code>pt_wired-v11</code>, <code>pt_wired-v13</code><br><code>high_rate_cdr</code> (<code>750 MHz</code>, <code>3.0 Gb/s</code>)</td>
      <td><code>FF 3.35 V</code>, <code>TT 3.30 V</code>,<br><code>SS 3.50 V</code></td>
      <td>Directly selects <strong><code>band = 1</code></strong> (<code>fallback = False</code>) across all corners (<code>margin 0.76–1.82 V &gt;= 0.40 V</code>).</td>
    </tr>
    <tr>
      <td><code>test_ss_315_600mhz_falls_back_on_vctrl_margin…</code></td>
      <td><code>pt_wired</code> <code>data_cdr</code> @ <code>600 MHz</code></td>
      <td><code>SS 3.15 V / 85 °C</code></td>
      <td><strong>Crucial edge case:</strong> <code>band=0</code> reaches <code>599.2 MHz</code> (<code>-0.13%</code>, inside <code>±1%</code> counter tolerance!), so <code>freq_ok=True</code>, but <code>VCTRL = VREG = 2.82 V</code> (<code>margin 0.000 V &lt; 0.40 V</code>) forces fallback to <code>band=1</code>.</td>
    </tr>
    <tr>
      <td><code>test_counter_shortfall_triggers_band1_fallback…</code></td>
      <td><code>pt_wired</code> without ATB meter</td>
      <td>Slow VCO (<code>560 MHz</code> @ band 0)</td>
      <td>Proves counter-only boards (no <code>atb_read</code> hook) still catch <code>band=0</code> ceiling shortfall via <code>freq_count_a</code> and fall back to <code>band=1</code>.</td>
    </tr>
    <tr>
      <td><code>test_band_written_while_stopped_and_atb1_41…</code></td>
      <td><code>pt_wired</code> live SPI trace audit</td>
      <td><code>TT 3.30 V</code> (<code>cdr.state=active</code>)</td>
      <td>Audits every SPI commit: proves <code>0xAB</code> <code>band</code> never changes while active, ATB1 code <code>41</code> never closes while active (<code>DBG-04 (4)</code>), and FLL re-locks at exit.</td>
    </tr>
    <tr>
      <td><code>test_pt_rf_host_follow_on_ring_c_recovers_band_1…</code></td>
      <td><code>pt_rf</code> <code>host_clk=5, conv_sample=5</code></td>
      <td><code>FF</code>, <code>TT</code>, <code>SS 3.15 V</code></td>
      <td>Proves break-before-make consumer deselect/restore recovers <code>ring_c.config.band = 1</code> without tripping rule 53 (<code>0x35</code>), and confirms <code>ring_l.config.band == 1</code>.</td>
    </tr>
    <tr>
      <td><code>test_untrimmed_ss_315_high_rate_750mhz_raises…</code><br>&amp; <code>test_pll_island_off…</code></td>
      <td>Negative controls</td>
      <td>Untrimmed <code>SS 3.15 V</code> @ <code>750 MHz</code> &amp; <code>pll=0</code></td>
      <td>Raises <code>CdrLockError</code> when even <code>band=1</code> saturates at <code>645.5 MHz &lt; 750 MHz</code> (leaving CDR stopped), and refuses <code>pll=0</code> before the first SPI write.</td>
    </tr>
  </tbody>
</table>

<h3>4.3 Does <code>pt_rf</code> Host-Follow Use <code>ring_c</code> or <code>ring_l</code>, and Does the Band Rule Apply?</h3>

{hf_svg}

<ul>
  <li><strong>Which ring <code>pt_rf</code> uses:</strong> <code>pt_rf</code> has <strong>two</strong> host-follow paths locked to <code>H2D_CLK</code> (<code>clockmux.config.ring_ref = 3</code> [<code>h2d</code>] → <code>PREF</code>):
    <ol>
      <li><strong>Baseline TX-ring host-follow (<code>D-HF</code>, <code>spec/bring-up.md</code> §7.1, <code>tools/bringup/sequence.py:host_link</code>):</strong> Uses <strong><code>ring_l</code></strong> (<code>Xpll_tx</code>, macro <code>pt_pll_ring_core</code> r9d, register <code>0xAA</code> <code>ring_l.config</code>) feeding <code>host_prescale</code> with <code>debug.clk_select.host_clk = 1</code> (<code>internal_pll</code>). <code>pt_pll_ring_core</code> hard-ties <code>HOLD = VSS</code> and <strong>does not contain <code>pt_vfloor</code></strong>.</li>
      <li><strong>Dedicated <code>host_follow</code> mux selector (<code>P3-3</code> / <code>D2</code>, <code>debug.clk_select.host_clk = 5</code> and/or <code>conv_sample = 5</code>, used in external-LO RF modes where <code>REF_IN</code>/<code>AUX_CLK</code> carry the external LO):</strong> Uses <strong><code>ring_c</code></strong> (<code>Xpll_cdr</code>, macro <code>pt_pll_ring</code> v11, register <code>0xAB</code> <code>ring_c.config</code> → <code>prescale_hf</code>), where RTL commit rule 53 (<code>host_follow_needs_line_pll</code>, <code>TIM-04</code> in <code>rtl/pt_ctl_decode.sv:211-216</code>) enforces <code>ring_c.config.line_pll = 1</code> (<code>pfd_mode = 1, HOLD = 0</code>).</li>
    </ol>
  </li>
  <li><strong>Does the <code>band = 0 → 1</code> rule apply to <code>pt_rf</code> host-follow?</strong> <strong>No — keep <code>band = 1</code> (reset default) at all corners (<code>FF</code>, <code>TT</code>, <code>SS</code>) on BOTH <code>ring_l</code> and <code>ring_c</code> on <code>pt_rf</code>.</strong>
    <ul>
      <li>The <code>band = 0</code> rule exists solely for <code>pt_wired</code> Data CDR (<code>line_pll = 0, HOLD = 1</code>), where <code>pt_cdr</code>’s weak <code>~11.5 nA</code> vote OTA drives <code>CDR_VCTRL</code> directly against <code>pt_vfloor</code>’s subthreshold pull-up near <code>1.06–1.21 V</code>.</li>
      <li>In both <code>pt_rf</code> host-follow modes, <code>HOLD = 0</code> and the internal <code>~20 µA</code> integer-N PFD + charge pump drives <code>VCTRL</code> (<code>&gt; 1,000×</code> stronger than nA <code>pt_vfloor</code> leakage), whereas <code>band = 0</code> halves ring tail current (worse phase noise) and saturates at <code>599.2 MHz</code> at <code>SS 3.15 V / 85 °C</code> — failing both <code>640 MHz</code> (<code>16 × 40 MHz</code>) RF <code>host_follow</code> and <code>625 MHz</code> (<code>4 × 156.25 MHz</code>) full-rate <code>D-HF</code>.</li>
    </ul>
  </li>
</ul>

<div class="callout callout-green" style="margin-top:10px;">
  <div class="callout-title">Complete Reference Links (<code>2AMLogic/gf180-svalbard</code>)</div>
  <p style="margin-bottom:0; font-size:8.0pt;">
    • <strong>Merged PR &amp; Commit:</strong> <a href="https://github.com/2AMLogic/gf180-svalbard/pull/43">https://github.com/2AMLogic/gf180-svalbard/pull/43</a> (<code>main</code> @ <code>ee7325e3</code>)<br>
    • <strong>Updated Releases:</strong> <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_rf-v12">releases/tag/pt_rf-v12</a> · <a href="https://github.com/2AMLogic/gf180-svalbard/releases/tag/pt_wired-v13">releases/tag/pt_wired-v13</a><br>
    • <strong>Committed Evidence &amp; Code:</strong> <code>docs/reviews/evidence/provenance_v12_v13/</code> · <code>docs/reviews/evidence/v12_rf_release/ERRATA.md</code> · <code>projects/programmable_transceiver_platform/tools/bringup/v11_v12_bringup.py</code>
  </p>
</div>

</body>
</html>
"""


def _find_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(f'Required tool {name!r} not found on PATH')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out-pdf', type=Path, default=DEFAULT_OUT_PDF, help='Destination PDF path')
    ap.add_argument('--out-html', type=Path, default=None, help='Optional HTML output path')
    ap.add_argument('--pages-dir', type=Path, default=None, help='Optional directory for rasterized PNG pages')
    args = ap.parse_args()

    weasyprint_bin = _find_tool('weasyprint')
    html_text = build_html()
    args.out_pdf.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = args.out_html if args.out_html is not None else (Path(tmpdir) / 'report.html')
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(html_text, encoding='utf-8')
        subprocess.run([weasyprint_bin, str(html_path), str(args.out_pdf)], check=True)
    print(f'Wrote PDF: {args.out_pdf} ({args.out_pdf.stat().st_size} B)')

    if args.pages_dir is not None:
        pdftoppm_bin = _find_tool('pdftoppm')
        args.pages_dir.mkdir(parents=True, exist_ok=True)
        for old_png in args.pages_dir.glob('page-*.png'):
            old_png.unlink()
        subprocess.run([pdftoppm_bin, '-png', '-r', '175', str(args.out_pdf), str(args.pages_dir / 'page')], check=True)
        pages = sorted(args.pages_dir.glob('page-*.png'))
        print(f'Rendered {len(pages)} PNG pages in {args.pages_dir}: {[p.name for p in pages]}')


if __name__ == '__main__':
    main()
