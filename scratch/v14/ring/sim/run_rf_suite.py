#!/usr/bin/env python3
"""V14 RF 640 MHz / 16 Multi-Corner (-40 C, 22/27/32 C, 85 C) Full Multi-Block R+C Signoff Suite (A/B vs V11):
- Co-simulates actual GDS-extracted scratch/v14/ring/eco/pll_ring_v14.rc.spice.gz (and A/B baseline
  V11 scratch/v11/floor/vf.rc.spice.gz from 3b2023c9...) inside the full RF board R+C harness
  (pt_pll_ring + pt_cdr + pt_prescale + pt_clockmux + routed SPEF wires + regulated pt_pll_vreg2 rails).
- Covers both Cold Acquisition (1500 ns checkpoint + settled window) and Accelerated Warm-Restart
  (500 ns active + 100 ns disabled + post-restart, scoring both 1560 ns total [960 ns post-restart]
  and settled window) across:
    * Nominal : FF/3.30V/22C, TT/3.30V/27C, SS/3.50V/32C (+ V11 A/B)
    * Hot 85C : FF/3.35V/85C, TT/3.30V/85C, SS/3.15V/85C, SS/3.50V/85C (+ V11 A/B at 85C)
    * Cold    : FF/3.35V/-40C
- Enforces OMP_NUM_THREADS=1 and max_workers=2 concurrent ngspice jobs.
- Writes scratch/v14/ring/records/rf_640_multi_corner_ab.json.
"""
import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
V10_RF = ROOT / "scratch/v10/rf-startup"
sys.path.insert(0, str(V10_RF))
import sparse  # noqa: E402

V14_RC_GZ = HERE.parent / "eco/pll_ring_v14.rc.spice.gz"
V11_RC_GZ = ROOT / "scratch/v11/floor/vf.rc.spice.gz"
RCX_JSON = HERE.parent / "records/rcx.json"
REC_FILE = HERE.parent / "records/rf_640_multi_corner_ab.json"
NGSPICE = os.environ.get("NGSPICE_BIN", "/Users/rwalters/.local/bin/ngspice")
PDK_ROOT = os.environ.get("PDK_ROOT", "/Users/rwalters/pdks/pdk-root")

CLOCKS = {
    "clockmux.H2D": 40.0,
    "cdr.REF_IN": 40.0,
    "pll_cdr.REF": 40.0,
    "pll_cdr.PH0": 640.0,
    "prescale_hf.CK_IN": 640.0,
    "pll_cdr.FBCK": 40.0,
    "clockmux.HF": 40.0,
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def scale_pwl_block(deck_txt: str, prefix: str, scale: float) -> str:
    old = deck_txt.split(prefix)[1].split("+ )")[0]
    rows = old.strip().splitlines()
    out = []
    for r in rows:
        tok = r.split()
        out.append(f"+ {tok[1]} {float(tok[2]) * scale:.14e}")
    return deck_txt.replace(prefix + old, prefix + "\n" + "\n".join(out) + "\n")


def build_rf_deck(wd: Path, spec: dict, v14_nodes: dict) -> dict:
    corner = spec["corner"]
    mode = spec["mode"]
    temp_c = spec["temp_c"]
    v_sup = spec["v_sup"]
    use_v14 = spec.get("use_v14", True)
    assert corner in ("ff", "tt", "ss") and mode in ("cold", "restart")

    sparse.build(wd, corner, "sparse")
    meta_p = wd / "inputs.json"
    deck_p = wd / "tb.cir"
    ring_p = wd / "pt_pll_ring.rc.spice"

    m = json.loads(meta_p.read_text())
    t_en = m["enable_ns"]
    v_base = 3.5 if corner == "ss" else 3.3
    v_base_str = "3.5" if corner == "ss" else "3.3"
    v_sup_str = f"{v_sup:g}"
    scale = v_sup / v_base

    rc_gz = V14_RC_GZ if use_v14 else V11_RC_GZ
    rc_bytes = gzip.decompress(rc_gz.read_bytes())
    old_subckt = next(
        l for l in ring_p.read_text().replace("\n+", " ").splitlines() if l.lower().startswith(".subckt pt_pll_ring ")
    )
    new_subckt = next(
        l for l in rc_bytes.decode().replace("\n+", " ").splitlines() if l.lower().startswith(".subckt pt_pll_ring ")
    )
    assert old_subckt.split() == new_subckt.split(), "Port order mismatch against RF harness!"
    ring_p.write_bytes(rc_bytes)

    if use_v14:
        probes = {
            "registered_hold": f"v(xpll.{v14_nodes.get('HOLDS_probe', 'xhf.q.t0')})",
            "reset": f"v(xpll.{v14_nodes['ENB_probe']})",
            "floor_gate": f"v(xpll.{v14_nodes['VFG_probe']})",
            "floor_p": f"v(xpll.{v14_nodes['VFP_probe']})",
            "lk_integrator": f"v(xpll.{v14_nodes['LK_probe']})",
            "lkq_latch": f"v(xpll.{v14_nodes['LKQ_probe']})",
        }
    else:
        lock_top_net = m["Pll"]["LOCK"]
        probes = {
            "registered_hold": "v(xpll.xhf.q.t3)",
            "reset": "v(xpll.xhf.enb.t11)",
            "floor_gate": "v(xpll.a_9000_79468#)",
            "floor_p": "v(xpll.a_12912_77156#)",
            "lk_integrator": f"v({lock_top_net})",
            "lkq_latch": f"v({lock_top_net})",
        }

    extra = " " + " ".join(probes.values())
    s = deck_p.read_text().replace("/foss/pdks/gf180mcuD", f"{PDK_ROOT}/gf180mcuD")
    s = s.replace(".option sparse method", ".option klu method")
    s = re.sub(r"^\.temp\s+-?\d+", f".temp {temp_c}", s, count=1, flags=re.M)
    s = "\n".join(line + extra if line.startswith((".save ", "wrdata ")) else line for line in s.splitlines()) + "\n"
    s = s.replace(
        f"Vstep step 0 pulse(0 1 {t_en-1}n 12p 12p 12p 48p)",
        f"Vstep step 0 PWL(0 0 {t_en-1}n 0 {t_en-0.95}n 1)",
    )

    # Scale board supply & proportional pt_pll_vreg2 rails if v_sup != v_base
    if abs(scale - 1.0) > 1e-6:
        for rail in ("tx", "rx"):
            s = scale_pwl_block(s, f"V{rail}rail {rail} 0 PWL(", scale)
        for vsrc in ("VS vdd ", "VBY byp ", "VDIST dist ", "VTX txen ", "VHF hfen ", "VRX ens ", "VH2D ref "):
            s = "\n".join(
                re.sub(rf"\b{re.escape(v_base_str)}\b", v_sup_str, ln) if ln.startswith(vsrc) else ln
                for ln in s.splitlines()
            ) + "\n"

    active_win_ns = spec.get("active_win_ns", 3400 if (corner == "ss" and v_sup < 3.3) else (2800 if corner == "ss" else 1600))
    if mode == "cold":
        stop_ns = active_win_ns
        s = s.replace(f"tran 500n {t_en+320}n 0 2u", f"tran 500n {t_en+stop_ns}n 0 2u")
    else:
        stop_ns = 600 + active_win_ns
        for rail in ("tx", "rx"):
            prefix = f"V{rail}rail {rail} 0 PWL("
            old = s.split(prefix)[1].split("+ )")[0]
            rows = old.strip().splitlines()
            arr = np.array([r.split()[1:] for r in rows], float)
            times = arr[:, 0] * 1e9 - t_en
            out = []
            for line, x in zip(rows, times):
                if x <= 450:
                    out.append(line)
                elif 100500 <= x <= 100565 or x >= 201000:
                    shift = 100000 if x < 201000 else 200400
                    out.append(f"+ {(x + t_en - shift) * 1e-9:.14e} {line.split()[2]}")
            out.insert(int(np.sum(times <= 450)), f"+ {(t_en + 450) * 1e-9:.14e} {np.interp(450, times, arr[:, 1]):.14e}")
            if float(out[-1].split()[1]) * 1e9 < t_en + stop_ns:
                out.append(f"+ {(t_en + stop_ns + 100) * 1e-9:.14e} {out[-1].split()[2]}")
            s = s.replace(prefix + old, prefix + "\n" + "\n".join(out) + "\n")

        orig_vrx = f"VRX ens 0 PWL(0 0 {t_en}n 0 {t_en}.1n {v_sup_str})"
        assert s.count(orig_vrx) == 1, f"Expected '{orig_vrx}' in deck!"
        s = s.replace(
            orig_vrx,
            orig_vrx[:-1] + f" {t_en+500}n {v_sup_str} {t_en+500}.1n 0 {t_en+600}n 0 {t_en+600}.1n {v_sup_str})",
        )
        s = s.replace(f"tran 500n {t_en+320}n 0 2u", f"tran 500n {t_en+stop_ns}n 0 2u")

    deck_p.write_text(s)
    m["columns"].extend(list(probes.keys()))
    m.update(
        macro="v14" if use_v14 else "v11",
        mode=mode,
        temp_c=temp_c,
        v_sup_V=float(v_sup),
        stop_ns=stop_ns,
        active_win_ns=active_win_ns,
        rc_gz_sha256=sha256_bytes(rc_gz.read_bytes()),
        tb_sha256=sha256_bytes(deck_p.read_bytes()),
    )
    meta_p.write_text(json.dumps(m, indent=2) + "\n")
    return m


def score_window(t: np.ndarray, x: dict[str, np.ndarray], win_stop: float) -> dict:
    clk_out = {}
    for name, target in CLOCKS.items():
        rail = x["rx"] if name in ("pll_cdr.PH0", "prescale_hf.CK_IN", "pll_cdr.FBCK") else x["vdd"]
        z = x[name] - 0.5 * rail
        j = np.flatnonzero((z[:-1] <= 0) & (z[1:] > 0) & (t[1:] >= 0.0))
        edges = t[j] - z[j] * np.diff(t)[j] / np.where(np.diff(z)[j] == 0, 1e-30, np.diff(z)[j])
        edges = edges[(edges >= 0.0) & (edges <= win_stop)]
        late100 = edges[edges >= win_stop - 100.0]
        periods = np.diff(edges)
        abrupt = (
            np.flatnonzero(periods[1:-1] > 2.0 * np.maximum(periods[:-2], periods[2:])) + 1
            if len(periods) >= 3
            else np.array([], dtype=int)
        )
        clk_out[name] = {
            "target_MHz": target,
            "total_rises": int(len(edges)),
            "first_rise_ns": round(float(edges[0]), 4) if len(edges) else None,
            "MHz_last100": round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
            "abrupt_pauses_ns": [round(float(v), 4) for v in edges[abrupt]],
            "_edges": edges,
        }

    for div_clk in ("clockmux.HF", "pll_cdr.FBCK"):
        e_div = clk_out[div_clk]["_edges"]
        e_ph0 = clk_out["pll_cdr.PH0"]["_edges"]
        late_div = e_div[e_div >= win_stop - 105.0]
        counts = np.diff(np.searchsorted(e_ph0, late_div)).tolist() if len(late_div) > 1 else []
        clk_out[div_clk]["div_counts_last105"] = counts

    for v in clk_out.values():
        v.pop("_edges", None)

    act = (t >= 5.0) & (t <= win_stop)
    ta = t[act]
    rx_act = x["rx"][act]
    lock_act = x["pll_cdr.LOCK"][act]
    zl = lock_act - 0.5 * rx_act
    jr = np.flatnonzero((zl[:-1] < 0) & (zl[1:] >= 0))
    jf = np.flatnonzero((zl[:-1] >= 0) & (zl[1:] < 0))
    rises = (ta[jr] - zl[jr] * np.diff(ta)[jr] / np.where(np.diff(zl)[jr] == 0, 1e-30, np.diff(zl)[jr])).tolist()
    falls = (ta[jf] - zl[jf] * np.diff(ta)[jf] / np.where(np.diff(zl)[jf] == 0, 1e-30, np.diff(zl)[jf])).tolist()
    if rises:
        r0 = rises[0]
        falls_after = [round(float(f), 4) for f in falls if f > r0]
        m_after = ta >= (r0 + 15.0)
        sust_pct = float(100.0 * np.mean(zl[ta >= (r0 + 1.0)] >= 0.0)) if np.any(ta >= (r0 + 1.0)) else 100.0
        min_after = float(np.min(lock_act[m_after])) if np.any(m_after) else float(lock_act[-1])
        min_ratio = float(np.min(lock_act[m_after] / np.maximum(rx_act[m_after], 1e-6))) if np.any(m_after) else 1.0
    else:
        r0 = None
        falls_after = []
        sust_pct = 0.0
        min_after = None
        min_ratio = 0.0

    vc = x["pll_cdr.ATB_VCTRL"]
    vc_late = vc[(t >= win_stop - 100.0) & (t <= win_stop)]
    vfg = x["floor_gate"]
    rx_end = float(x["rx"][t <= win_stop][-1])
    lock_end = float(x["pll_cdr.LOCK"][t <= win_stop][-1])
    return {
        "rx_rail_end_V": round(rx_end, 4),
        "clocks": clk_out,
        "lock": {
            "rises_ns": [round(float(r), 4) for r in rises],
            "falls_after_rise_ns": falls_after,
            "first_rise_ns": round(float(r0), 4) if r0 is not None else None,
            "sustained_pct_after_rise": round(sust_pct, 4),
            "min_after_rise_V": round(min_after, 4) if min_after is not None else None,
            "min_after_rise_ratio_rx": round(min_ratio, 5),
            "end_V": round(lock_end, 4),
            "end_ratio_rx": round(lock_end / max(rx_end, 1e-6), 5),
            "single_clean_rise_100pct": (len(rises) == 1 and len(falls_after) == 0 and sust_pct == 100.0 and min_ratio >= 0.9),
        },
        "vctrl": {
            "min_active_V": round(float(np.min(vc[act])), 4),
            "max_active_V": round(float(np.max(vc[act])), 4),
            "late100_pp_mV": round(float((np.max(vc_late) - np.min(vc_late)) * 1000.0), 3) if len(vc_late) else None,
            "end_V": round(float(vc[t <= win_stop][-1]), 4),
        },
        "vfg": {
            "min_window_V": round(float(np.min(vfg[t <= win_stop])), 4),
            "end_V": round(float(vfg[t <= win_stop][-1]), 4),
        },
    }


def run_and_score_rf(spec: dict, root_tmp: Path, v14_nodes: dict) -> tuple[str, dict]:
    tag = spec["tag"]
    wd = root_tmp / tag
    m = build_rf_deck(wd, spec, v14_nodes)

    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    t0 = time.time()
    log_p = wd / "tb.cir.log"
    with open(log_p, "w") as lf:
        p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=7200)
    log = log_p.read_text(errors="replace")
    if p.returncode != 0 or any(k in log.lower() for k in ("aborted", "timestep too small", "singular matrix")):
        tb_p = wd / "tb.cir"
        tb_p.write_text(tb_p.read_text().replace(".option klu method", ".option sparse method"))
        with open(log_p, "w") as lf:
            p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=7200)
        log = log_p.read_text(errors="replace")
    dt = round(time.time() - t0, 2)
    assert p.returncode == 0, f"{tag} exited {p.returncode}:\n{log[-1500:]}"
    for bad in ("aborted", "error:", "no such vector", "timestep too small"):
        assert bad not in log.lower(), f"{tag} ngspice error ({bad}):\n{log[-1500:]}"

    a = np.loadtxt(wd / "tran.txt")
    assert np.isfinite(a).all()
    if np.any(np.diff(a[:, 0]) == 0):
        a = a[np.r_[np.diff(a[:, 0]) > 0, True]]
    t = a[:, 0] * 1e9 - m["enable_ns"]
    x = dict(zip(m["columns"], a[:, 1:].T, strict=True))
    vfg_min_entire = round(float(np.min(x["floor_gate"])), 4)

    res = {
        "tag": tag,
        "macro": m["macro"],
        "corner": spec["corner"],
        "temp_c": m["temp_c"],
        "v_sup_V": m["v_sup_V"],
        "mode": m["mode"],
        "stop_ns": m["stop_ns"],
        "sim_seconds": dt,
        "rc_gz_sha256": m["rc_gz_sha256"],
        "tb_sha256": m["tb_sha256"],
        "vfg_min_entire_transient_V": vfg_min_entire,
    }

    active_win = float(m["active_win_ns"])
    mode = m["mode"]
    use_v14 = m["macro"] == "v14"
    if mode == "cold":
        if active_win >= 1500.0:
            res["checkpoint_1500ns"] = score_window(t[t <= 1500.0], {k: v[t <= 1500.0] for k, v in x.items()}, 1500.0)
        w = score_window(t, x, active_win)
        res[f"settled_{int(active_win)}ns"] = w
        if spec.get("expect_headroom_untrimmed_nonlock"):
            # Untrimmed SS 3.15 V 85 C on RF (rx ~ 2.65 V): untouched V11 ct_ring9_kx2 f_max < 640 MHz (per ERRATA-rf.md 3.50 V SS trim rule);
            # verify continuous oscillation (0 pauses), VFG undershoot fix (>= -0.20 V), and truthful LOCK = 0 V (< 0.08 V, zero false lock)!
            res["pass"] = (
                w["clocks"]["pll_cdr.PH0"]["total_rises"] > 500
                and w["clocks"]["pll_cdr.PH0"]["abrupt_pauses_ns"] == []
                and w["clocks"]["prescale_hf.CK_IN"]["abrupt_pauses_ns"] == []
                and w["lock"]["rises_ns"] == []
                and w["lock"]["end_V"] < 0.10
                and vfg_min_entire >= -0.20
            )
        else:
            res["pass"] = (
                not use_v14
                or (
                    abs(w["clocks"]["pll_cdr.PH0"]["MHz_last100"] - 640.0) <= 2.5
                    and abs(w["clocks"]["clockmux.HF"]["MHz_last100"] - 40.0) <= 0.2
                    and len(w["clocks"]["clockmux.HF"]["div_counts_last105"]) >= 3
                    and all(d == 16 for d in w["clocks"]["clockmux.HF"]["div_counts_last105"])
                    and all(d == 16 for d in w["clocks"]["pll_cdr.FBCK"]["div_counts_last105"])
                    and w["clocks"]["pll_cdr.PH0"]["abrupt_pauses_ns"] == []
                    and w["clocks"]["prescale_hf.CK_IN"]["abrupt_pauses_ns"] == []
                    and w["lock"]["single_clean_rise_100pct"]
                    and vfg_min_entire >= -0.20
                )
            )
        print(
            f"[DONE {tag}] {dt:.1f}s | PH0={w['clocks']['pll_cdr.PH0']['MHz_last100']} MHz "
            f"div={w['clocks']['clockmux.HF']['div_counts_last105']} | pauses={w['clocks']['pll_cdr.PH0']['abrupt_pauses_ns']} "
            f"| LOCK={w['lock']['rises_ns']} end_ratio={w['lock']['end_ratio_rx']} | VFG_min={vfg_min_entire}V",
            flush=True,
        )
    else:
        moff = (t >= 560.0) & (t <= 599.0)
        off_ranges = {
            k: [round(float(np.min(x[k][moff])), 4), round(float(np.max(x[k][moff])), 4)]
            for k in ("pll_cdr.EN", "pll_cdr.HOLD", "pll_cdr.PH0", "pll_cdr.LOCK", "floor_gate", "pll_cdr.ATB_VCTRL")
        }
        m2 = t >= 550.0
        t2 = t[m2] - 600.0
        x2 = {k: v[m2] for k, v in x.items()}
        if active_win >= 960.0:
            # 500 ns on + 100 ns off + 960 ns post-restart == 1560 ns total warm-restart checkpoint!
            res["checkpoint_1560ns_total_960ns_post"] = score_window(
                t2[t2 <= 960.0], {k: v[t2 <= 960.0] for k, v in x2.items()}, 960.0
            )
        w2 = score_window(t2, x2, active_win)
        res["off_window_560_599ns"] = off_ranges
        res[f"second_settled_{int(active_win)}ns"] = w2
        res["pass"] = (
            not use_v14
            or (
                abs(w2["clocks"]["pll_cdr.PH0"]["MHz_last100"] - 640.0) <= 2.5
                and abs(w2["clocks"]["clockmux.HF"]["MHz_last100"] - 40.0) <= 0.2
                and len(w2["clocks"]["clockmux.HF"]["div_counts_last105"]) >= 3
                and all(d == 16 for d in w2["clocks"]["clockmux.HF"]["div_counts_last105"])
                and all(d == 16 for d in w2["clocks"]["pll_cdr.FBCK"]["div_counts_last105"])
                and w2["clocks"]["pll_cdr.PH0"]["abrupt_pauses_ns"] == []
                and w2["clocks"]["prescale_hf.CK_IN"]["abrupt_pauses_ns"] == []
                and off_ranges["pll_cdr.LOCK"][1] < 0.10
                and w2["lock"]["single_clean_rise_100pct"]
                and vfg_min_entire >= -0.20
            )
        )
        print(
            f"[DONE {tag}] {dt:.1f}s | 2nd PH0={w2['clocks']['pll_cdr.PH0']['MHz_last100']} MHz "
            f"div={w2['clocks']['clockmux.HF']['div_counts_last105']} | off_LOCK={off_ranges['pll_cdr.LOCK']} "
            f"| 2nd_LOCK={w2['lock']['rises_ns']} end_ratio={w2['lock']['end_ratio_rx']} | VFG_min={vfg_min_entire}V",
            flush=True,
        )
    return tag, res


def main() -> None:
    v14_nodes = json.loads(RCX_JSON.read_text())["key_extracted_nodes"]
    tmp_base = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    REC_FILE.parent.mkdir(parents=True, exist_ok=True)

    jobs = [
        # 1. Nominal Cold Acquisition & Warm-Restart (22/27/32 C)
        {"tag": "v14_rf_cold_ff_3v30_22c", "corner": "ff", "v_sup": 3.30, "temp_c": 22, "mode": "cold", "active_win_ns": 1550, "use_v14": True},
        {"tag": "v14_rf_cold_tt_3v30_27c", "corner": "tt", "v_sup": 3.30, "temp_c": 27, "mode": "cold", "active_win_ns": 1550, "use_v14": True},
        {"tag": "v14_rf_cold_ss_3v50_32c", "corner": "ss", "v_sup": 3.50, "temp_c": 32, "mode": "cold", "active_win_ns": 2900, "use_v14": True},
        {"tag": "v14_rf_restart_tt_3v30_27c", "corner": "tt", "v_sup": 3.30, "temp_c": 27, "mode": "restart", "active_win_ns": 1500, "use_v14": True},
        {"tag": "v14_rf_restart_ss_3v50_32c", "corner": "ss", "v_sup": 3.50, "temp_c": 32, "mode": "restart", "active_win_ns": 2900, "use_v14": True},

        # 2. Hot 85 C & Cold -40 C Cold Acquisition & Warm-Restart (fast FF/TT/untrimmed-guard first, long 3350ns SS 3.50V 85C pair together!)
        {"tag": "v14_rf_cold_ff_3v35_85c", "corner": "ff", "v_sup": 3.35, "temp_c": 85, "mode": "cold", "active_win_ns": 1550, "use_v14": True},
        {"tag": "v14_rf_restart_ff_3v35_85c", "corner": "ff", "v_sup": 3.35, "temp_c": 85, "mode": "restart", "active_win_ns": 1500, "use_v14": True},
        {"tag": "v14_rf_cold_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "mode": "cold", "active_win_ns": 2000, "use_v14": True},
        {"tag": "v14_rf_restart_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "mode": "restart", "active_win_ns": 2000, "use_v14": True},
        {"tag": "v14_rf_cold_ff_3v35_m40c", "corner": "ff", "v_sup": 3.35, "temp_c": -40, "mode": "cold", "active_win_ns": 1550, "use_v14": True},
        {"tag": "v14_rf_cold_ss_3v50_85c", "corner": "ss", "v_sup": 3.50, "temp_c": 85, "mode": "cold", "active_win_ns": 5600, "use_v14": True},
        {"tag": "v14_rf_restart_ss_3v50_85c", "corner": "ss", "v_sup": 3.50, "temp_c": 85, "mode": "restart", "active_win_ns": 5600, "use_v14": True},
        {"tag": "v11_rf_cold_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "mode": "cold", "active_win_ns": 2000, "use_v14": False},
        {"tag": "v14_rf_cold_ss_3v15_85c_untrimmed_guard", "corner": "ss", "v_sup": 3.15, "temp_c": 85, "mode": "cold", "active_win_ns": 1600, "use_v14": True, "expect_headroom_untrimmed_nonlock": True},
        {"tag": "v14_rf_restart_ff_3v35_m40c", "corner": "ff", "v_sup": 3.35, "temp_c": -40, "mode": "restart", "active_win_ns": 1500, "use_v14": True},
    ]

    ckpt_p = REC_FILE.parent / ".rf_ckpt.json"
    results: dict[str, dict] = {}
    if "--resume" in os.sys.argv and ckpt_p.exists():
        prev = json.loads(ckpt_p.read_text())
        for j in jobs:
            tag = j["tag"]
            if tag in prev and prev[tag].get("pass") is True:
                results[tag] = prev[tag]
                print(f"[CACHED PASS {tag}]", flush=True)
    todo_jobs = [j for j in jobs if j["tag"] not in results]
    errors = []
    with tempfile.TemporaryDirectory(prefix="v14-rf-suite-", dir=tmp_base) as td:
        root_tmp = Path(td)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = {pool.submit(run_and_score_rf, j, root_tmp, v14_nodes): j["tag"] for j in todo_jobs}
            for fut in concurrent.futures.as_completed(futs):
                jtag = futs[fut]
                try:
                    tag, r = fut.result()
                    results[tag] = r
                    ckpt_p.write_text(json.dumps(results, indent=2) + "\n")
                except Exception as exc:
                    print(f"[ERROR {jtag}] {exc}", flush=True)
                    errors.append((jtag, str(exc)))
    if errors:
        raise RuntimeError(f"RF jobs failed: {errors}")

    v14_only = [r for r in results.values() if r["macro"] == "v14"]
    rec = {
        "benchmark": "V14 RF 640 MHz / 16 Full Multi-Block R+C Multi-Corner (-40 C, 22/27/32 C, 85 C) Cold Start + Warm-Restart (A/B vs V11)",
        "v14_rc_spice_gz": str(V14_RC_GZ.relative_to(ROOT)),
        "v14_rc_spice_gz_sha256": sha256_bytes(V14_RC_GZ.read_bytes()),
        "v11_rc_spice_gz": str(V11_RC_GZ.relative_to(ROOT)),
        "v11_rc_spice_gz_sha256": sha256_bytes(V11_RC_GZ.read_bytes()),
        "runs": {k: results[k] for k in sorted(results)},
        "pass": all(r["pass"] for r in v14_only),
    }
    REC_FILE.write_text(json.dumps(rec, indent=2) + "\n")
    if rec["pass"] and ckpt_p.exists():
        ckpt_p.unlink()
    print("RF MULTI-CORNER SUITE PASS:", rec["pass"], flush=True)
    if not rec["pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
