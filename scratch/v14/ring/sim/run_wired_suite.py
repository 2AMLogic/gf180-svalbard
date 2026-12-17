#!/usr/bin/env python3
"""V14 Wired Multi-Corner (-40 C, 27 C, 85 C) Post-R+C Signoff Suite with A/B vs V11 (3b2023c9...):
  1. wired_multi_corner_ab.json :
     - 600 MHz / 16 & 640 MHz / 16 unforced startup across:
         * FF/3.30V/27C, TT/3.30V/27C, SS/3.30V/27C (+ V11 A/B)
         * FF/3.35V/85C, TT/3.30V/85C, SS/3.15V/85C, SS/3.50V/85C (+ V11 A/B at 85C)
         * FF/3.35V/-40C
     - Post-lock HOLD=1 handover at 85 C (TT/3.30V/85C & FF/3.35V/85C) proving 0.000 V LOCK droop.
  2. tim13_tt_spread.json       : TIM-13 TT 8-phase spread non-regression (<= 36.8 ps).
  3. low_vctrl_480_n10_ff.json  : Low-VCTRL 480 MHz / 10 FF (10 uA CP) V14 vs V11 A/B (< 45 mV pp).

Enforces OMP_NUM_THREADS=1 and max_workers=2 concurrent ngspice jobs.
"""
import concurrent.futures
import gzip
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ECO_DIR = HERE.parent / "eco"
REC_DIR = HERE.parent / "records"
V14_RC_GZ = ECO_DIR / "pll_ring_v14.rc.spice.gz"
V11_RC_GZ = ROOT / "scratch/v11/floor/vf.rc.spice.gz"
V10_WE = ROOT / "scratch/v10/wired-enable"
V11_RUNS = ROOT / "scratch/v11/ring/runs"
RCX_JSON = REC_DIR / "rcx.json"

NGSPICE = os.environ.get("NGSPICE_BIN", "/Users/rwalters/.local/bin/ngspice")
PDK_ROOT = os.environ.get("PDK_ROOT", "/Users/rwalters/pdks/pdk-root")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def unwrapped_8phase_spread(t_sec: np.ndarray, phases_v: list[np.ndarray], t_min_sec: float, th: float = 1.475) -> dict | None:
    C = []
    for v in phases_v:
        i = np.where((v[:-1] < th) & (v[1:] >= th))[0]
        if len(i) == 0:
            return None
        c = t_sec[i] + (th - v[i]) * (t_sec[i + 1] - t_sec[i]) / np.where(v[i + 1] - v[i] == 0, 1e-30, v[i + 1] - v[i])
        c = c[c > t_min_sec]
        if len(c) < 10:
            return None
        C.append(c)
    c0 = C[0]
    T = float(np.median(np.diff(c0)))
    phs = [0.0]
    for k in range(1, 8):
        ck = C[k]
        deltas = []
        for m in range(min(20, len(c0) - 1)):
            nxt = ck[ck > c0[m]]
            if len(nxt) and (nxt[0] - c0[m]) < 1.2 * T:
                deltas.append(float(nxt[0] - c0[m]))
        if not deltas:
            return None
        phs.append(float(np.median(deltas)))
    phs = sorted(phs)
    sp_arr = np.diff(phs + [phs[0] + T])
    return {
        "freq_MHz": round(float(1e-6 / T), 3),
        "ideal_octant_ps": round(float(T / 8.0 * 1e12), 3),
        "spacings_ps": [round(float(s * 1e12), 3) for s in sp_arr],
        "worst_dev_ps": round(float(np.max(np.abs(sp_arr - T / 8.0)) * 1e12), 3),
    }


def crossings(t: np.ndarray, y: np.ndarray, level: float, direction: str = "rise") -> np.ndarray:
    z = y - level
    if direction == "rise":
        idx = np.flatnonzero((z[:-1] < 0) & (z[1:] >= 0))
    else:
        idx = np.flatnonzero((z[:-1] >= 0) & (z[1:] < 0))
    if len(idx) == 0:
        return np.array([], dtype=float)
    dt = t[idx + 1] - t[idx]
    dz = z[idx + 1] - z[idx]
    return t[idx] - z[idx] * dt / np.where(dz == 0, 1e-30, dz)


def lock_metrics(t_ns: np.ndarray, v_lock: np.ndarray, rail: float = 2.95, start_ns: float = 22.0) -> dict:
    th = 0.5 * rail
    mask = t_ns >= start_ns
    tm = t_ns[mask]
    ym = v_lock[mask]
    rises = crossings(tm, ym, th, "rise")
    falls = crossings(tm, ym, th, "fall")
    duty_total_pct = float(100.0 * np.mean(ym >= th)) if len(ym) else 0.0
    if len(rises) > 0:
        first_rise = float(rises[0])
        after_mask = tm >= (first_rise + 5.0)
        falls_after = falls[falls > first_rise].tolist()
        sustained_pct = float(100.0 * np.mean(ym[after_mask] >= th)) if np.any(after_mask) else 100.0
        min_after_rise = float(np.min(ym[after_mask])) if np.any(after_mask) else float(ym[-1])
    else:
        first_rise = None
        falls_after = []
        sustained_pct = 0.0
        min_after_rise = None
    return {
        "rail_V": round(rail, 4),
        "threshold_V": round(th, 4),
        "rises_ns": [round(float(x), 4) for x in rises],
        "falls_after_rise_ns": [round(float(x), 4) for x in falls_after],
        "first_rise_ns": round(first_rise, 4) if first_rise is not None else None,
        "sustained_pct_after_rise": round(sustained_pct, 4),
        "duty_after_22ns_pct": round(duty_total_pct, 4),
        "min_after_rise_V": round(min_after_rise, 4) if min_after_rise is not None else None,
        "min_after_rise_ratio_vring": round(min_after_rise / rail, 5) if min_after_rise is not None else None,
        "end_V": round(float(v_lock[-1]), 4),
        "single_clean_rise_100pct": (
            len(rises) == 1 and len(falls_after) == 0 and sustained_pct == 100.0 and (min_after_rise or 0.0) >= 0.9 * rail
        ),
    }


def build_wired_deck(
    wd: Path,
    corner: str,
    v14_nodes: dict,
    stop_ns: int = 1300,
    use_v14: bool = True,
    temp_c: int = 27,
    v_sup: float = 3.30,
    mode: str = "600_n16",
) -> tuple[Path, list[str], dict]:
    base_name = "kx2L-" + ("ffa" if corner == "ff" else corner)
    src = (V11_RUNS / base_name / "tb.cir").read_text()

    v_ring = round(v_sup * (2.95 / 3.30), 4)
    rc_gz = V14_RC_GZ if use_v14 else V11_RC_GZ
    rc_bytes = gzip.decompress(rc_gz.read_bytes())
    (wd / "pt_pll_ring.rc.spice").write_bytes(rc_bytes)
    for k in ("cdr.rcfix.spice", "ptrim.ext.spice", "slicer.ext.spice"):
        (wd / k).write_bytes(gzip.decompress((V10_WE / (k + ".gz")).read_bytes()))

    if use_v14:
        vfg_node = f"xpll.{v14_nodes['VFG_probe']}"
        lk_node = f"xpll.{v14_nodes['LK_probe']}"
        lkq_node = f"xpll.{v14_nodes['LKQ_probe']}"
        enb_node = f"xpll.{v14_nodes['ENB_probe']}"
        holds_node = f"xpll.{v14_nodes.get('HOLDS_probe', 'xhf.q.t0')}"
    else:
        vfg_node = "xpll.a_9000_79468#"
        lk_node = "lock"
        lkq_node = "lock"
        enb_node = "xpll.xhf.enb.t11"
        holds_node = "xpll.xhf.q.t3"

    extra_vecs = [
        "v(enr)",
        f"v({holds_node})",
        f"v({enb_node})",
        f"v({vfg_node})",
        f"v({lk_node})",
        f"v({lkq_node})",
        "v(fbck)",
        "v(lock)",
        "v(refp)",
        "v(ph1)",
        "v(ph2)",
        "v(ph3)",
        "v(ph4)",
        "v(ph5)",
        "v(ph6)",
        "v(ph7)",
    ]
    extra_str = " " + " ".join(extra_vecs)

    pure_pfd = mode in ("600_n16_pfd", "640_n16", "480_n10", "handover_hold1_85c")
    sw_prefixes = (
        ".model swb", ".model swa", "BCKQ ", "BQB ", "VCM ", "VIP ", "VIN ", "RSP ", "RSN ", "CSP ", "CSN ",
        "BSd", "BSe", "BNC", "SMd", "SMe", "CMM", "BMB", "SLd", "SLe", "CSL",
        "Rd0", "Rd1", "Rd2", "Rd3", "Re0", "Re1", "Re2", "Re3",
        "Cd0", "Cd1", "Cd2", "Cd3", "Ce0", "Ce1", "Ce2", "Ce3",
        "BGd", "BGe", "SGd", "SGe", "CGd", "CGe", "SHd", "SHe", "CHd", "CHe",
        "BXd", "BXe", "SCd", "SCe", "CCd", "CCe", "SPe", "CPe",
        "BRup", "BRdn", "SVup", "SVdn", "CVup", "CVdn", "SMup", "SMdn", "CMup", "CMdn",
        "SSup", "SSdn", "CSup", "CSdn", "BDup", "BDdn", "RDup", "RDdn", "CDup", "CDdn", "RFU", "RFD",
    )
    target_mhz = 600.0
    target_div = 16
    lines = []
    for line in src.splitlines():
        line = line.replace("/foss/pdks/gf180mcuD", f"{PDK_ROOT}/gf180mcuD")
        if line.startswith((".ic ", "VPC ", "VPRE ", "SPRE ", ".model swpre ")):
            continue
        if pure_pfd and line.startswith(sw_prefixes):
            continue
        if pure_pfd and line.startswith("XPLL "):
            for i in range(4):
                lines.append(f"VFU{i} fu{i} 0 0\nVFD{i} fd{i} 0 0\nVDUM_D{i} d{i} 0 0\nVDUM_U{i} up{i} 0 0\nVDUM_N{i} dn{i} 0 0")
            lines.append("VDUM_Q qck 0 0")
        if line.startswith(".option temp="):
            line = f".option temp={temp_c} gmin=1e-12 reltol=1e-3"
        if line.startswith(".option method="):
            line = ".option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10"
        if line.startswith("VDD "):
            line = f"VDD vdd 0 {v_sup}"
        if line.startswith("VREG "):
            line = f"VREG vreg 0 {v_ring}"
        if line.startswith("VEN "):
            line = f"VEN ens 0 PWL(0 0 10n 0 22n {v_sup})"
        if line.startswith("VENR "):
            line = f"VENR ensr 0 PWL(0 0 10n 0 22n {v_ring})"
        if line.startswith("VPFD "):
            line = f"VPFD pfd 0 {v_sup}"
        if line.startswith("VREF "):
            line = f"VREF refs 0 PULSE(0 {v_sup} 5n 200p 200p 1.313333e-08 2.666667e-08)"

        if mode == "600_n16_pfd":
            target_mhz = 600.0
            target_div = 16
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
        elif mode == "640_n16":
            target_mhz = 640.0
            target_div = 16
            if line.startswith("VREF "):
                line = f"VREF refs 0 PULSE(0 {v_sup} 5n 200p 200p 1.230000e-08 2.500000e-08)"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
        elif mode == "480_n10":
            target_mhz = 480.0
            target_div = 10
            if line.startswith("VREF "):
                line = f"VREF refs 0 PULSE(0 {v_sup} 5n 200p 200p 1.021667e-08 2.083333e-08)"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
            if line.startswith("XPLL "):
                line = line.replace(" vctrl 0 0 0 0 vreg ", " vctrl 0 vreg 0 0 0 ")
        elif mode == "handover_hold1_85c":
            target_mhz = 600.0
            target_div = 16
            if line.startswith("VPFD "):
                line = f"VPFD pfd 0 PWL(0 {v_sup} 1250n {v_sup} 1251n 0)"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"

        if line.startswith((".save ", "wrdata ")):
            line = line + extra_str
        line = line.replace("tran 5p 300n 0 4p uic", f"tran 10n {stop_ns}n 0 80p")
        lines.append(line)
        if line == "set wr_singlescale":
            lines.append("set numdgt=13")

    tb = wd / "tb.cir"
    tb.write_text("\n".join(lines) + "\n")
    wr_line = next(l for l in lines if l.startswith("wrdata "))
    col_names = wr_line.split()[2:]
    meta = {
        "corner": corner,
        "temp_c": temp_c,
        "v_sup_V": v_sup,
        "v_ring_V": v_ring,
        "stop_ns": stop_ns,
        "mode": mode,
        "target_MHz": target_mhz,
        "target_div": target_div,
        "macro": "v14" if use_v14 else "v11",
        "rc_gz_sha256": sha256_bytes(rc_gz.read_bytes()),
        "rc_uncompressed_sha256": sha256_bytes(rc_bytes),
        "tb_sha256": sha256_bytes(tb.read_bytes()),
        "probes": {"vfg": vfg_node, "lk": lk_node, "lkq": lkq_node, "enb": enb_node, "holds": holds_node},
    }
    return tb, col_names, meta


def run_ngspice_deck(wd: Path) -> tuple[int, float, str]:
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    t0 = time.time()
    log_p = wd / "tb.cir.log"
    with open(log_p, "w") as lf:
        p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=3600)
    log = log_p.read_text(errors="replace")
    if p.returncode != 0 or any(k in log.lower() for k in ("aborted", "timestep too small", "singular matrix")):
        tb_p = wd / "tb.cir"
        txt = tb_p.read_text()
        if ".options klu" in txt:
            tb_p.write_text(txt.replace(".options klu", ".options sparse"))
            with open(log_p, "w") as lf:
                p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env, timeout=3600)
            log = log_p.read_text(errors="replace")
    dt = round(time.time() - t0, 2)
    return p.returncode, dt, log


def analyze_wired_run(wd: Path, col_names: list[str], meta: dict) -> dict:
    log = (wd / "tb.cir.log").read_text()
    for bad in ("aborted", "Error:", "no such vector", "timestep too small"):
        assert bad.lower() not in log.lower(), f"ngspice error ({bad}) in {wd}:\n{log[-1500:]}"

    a = np.loadtxt(wd / "tran.txt")
    t = a[:, 0] * 1e9
    stop = meta["stop_ns"]
    v_ring = meta["v_ring_V"]
    v_sup = meta["v_sup_V"]
    assert t[0] < 0.001 and abs(t[-1] - stop) < 0.01 and np.isfinite(a).all()
    x = dict(zip(col_names, a[:, 1:].T, strict=True))

    edges = {}
    clk_stats = {}
    for name, rail in [("ph0", v_ring), ("ckp0", v_sup), ("fbck", v_ring), ("refp", v_ring)]:
        y = x[f"v({name})"]
        e = crossings(t, y, 0.5 * rail, "rise")
        e = e[e >= 10.0]
        edges[name] = e
        late = e[e >= stop - 150.0]
        late100 = e[e >= stop - 100.0]
        periods = np.diff(e)
        abrupt = (
            np.flatnonzero(periods[1:-1] > 2.0 * np.maximum(periods[:-2], periods[2:])) + 1
            if len(periods) >= 3
            else np.array([], dtype=int)
        )
        clk_stats[name] = {
            "total_rises": int(len(e)),
            "first_rise_ns": round(float(e[0]), 4) if len(e) else None,
            "max_gap_including_tail_ns": round(float(np.max(np.diff(np.r_[e, t[-1]]))), 4) if len(e) else None,
            "abrupt_stalls_ns": [round(float(v), 4) for v in e[abrupt]],
            "last150_MHz": round(float(1000.0 / np.mean(np.diff(late))), 4) if len(late) > 1 else None,
            "last100_MHz": round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
        }

    fb_late = edges["fbck"][edges["fbck"] >= stop - 150.0]
    div_counts = np.diff(np.searchsorted(edges["ph0"], fb_late)).tolist() if len(fb_late) > 1 else []

    vc = x["v(vctrl)"]
    vc_late100 = vc[t >= stop - 100.0]
    vfg = x[f"v({meta['probes']['vfg']})"]
    lk_v = x[f"v({meta['probes']['lk']})"]
    lkq_v = x[f"v({meta['probes']['lkq']})"]
    holds_v = x[f"v({meta['probes']['holds']})"]
    lock_v = x["v(lock)"]

    sp_cl = unwrapped_8phase_spread(a[:, 0], [x[f"v(ph{k})"] for k in range(8)], (stop - 100.0) * 1e-9, 0.5 * v_ring)
    ph_spread_ps = sp_cl["worst_dev_ps"] if sp_cl else None

    out = {
        "meta": meta,
        "rows": int(len(t)),
        "clocks": clk_stats,
        "division_last150": div_counts,
        "vctrl": {
            "min_after_22ns_V": round(float(np.min(vc[t >= 22.0])), 4),
            "max_after_22ns_V": round(float(np.max(vc[t >= 22.0])), 4),
            "end_V": round(float(vc[-1]), 4),
            "late100_pp_mV": round(float((np.max(vc_late100) - np.min(vc_late100)) * 1000.0), 3),
        },
        "vfg": {
            "min_all_V": round(float(np.min(vfg)), 4),
            "min_after_22ns_V": round(float(np.min(vfg[t >= 22.0])), 4),
            "late100_pp_mV": round(float((np.max(vfg[t >= stop - 100.0]) - np.min(vfg[t >= stop - 100.0])) * 1000.0), 3),
            "end_V": round(float(vfg[-1]), 4),
        },
        "lk_integrator_end_V": round(float(lk_v[-1]), 4),
        "lkq_latch_end_V": round(float(lkq_v[-1]), 4),
        "lock": lock_metrics(t, lock_v, v_ring, 22.0),
        "closed_loop_8phase_worst_dev_ps": ph_spread_ps,
    }
    if meta["mode"] == "handover_hold1_85c":
        m_ho = t >= 1290.0
        l_start = float(np.interp(1290.0, t, lock_v))
        l_end = float(lock_v[-1])
        out["handover_85c_window"] = {
            "holds_min_V": round(float(np.min(holds_v[t >= 1300.0])), 4),
            "lk_min_V": round(float(np.min(lk_v[m_ho])), 5),
            "lk_end_V": round(float(lk_v[-1]), 5),
            "lock_min_V": round(float(np.min(lock_v[m_ho])), 5),
            "lock_end_V": round(l_end, 5),
            "lock_droop_V": round(max(0.0, l_start - l_end), 5),
            "lock_falls_ns": [round(float(v), 4) for v in crossings(t[m_ho], lock_v[m_ho], 0.5 * v_ring, "fall")],
        }
    return out


def run_one_wired_job(spec: dict, root_tmp: Path, v14_nodes: dict) -> tuple[str, dict]:
    tag = spec["tag"]
    wd = root_tmp / tag
    wd.mkdir(parents=True, exist_ok=True)
    _, cols, meta = build_wired_deck(
        wd,
        corner=spec["corner"],
        v14_nodes=v14_nodes,
        stop_ns=spec.get("stop_ns", 1400),
        use_v14=spec.get("use_v14", True),
        temp_c=spec.get("temp_c", 27),
        v_sup=spec.get("v_sup", 3.30),
        mode=spec.get("mode", "600_n16"),
    )
    rc, dt, _ = run_ngspice_deck(wd)
    assert rc == 0, f"{tag} exited with {rc}"
    res = analyze_wired_run(wd, cols, meta)
    res["sim_seconds"] = dt
    print(
        f"[DONE {tag}] {dt:.1f}s | PH0={res['clocks']['ph0']['last100_MHz']} MHz div={res['division_last150']} "
        f"| stalls={len(res['clocks']['ph0']['abrupt_stalls_ns'])} | VFG_min={res['vfg']['min_all_V']} V "
        f"| LOCK={res['lock']['rises_ns']} falls={res['lock']['falls_after_rise_ns']} end={res['lock']['end_V']}V",
        flush=True,
    )
    return tag, res


def run_tim13_openloop(root_tmp: Path, use_v14: bool, vctrl_v: float, tag: str) -> dict:
    wd = root_tmp / tag
    wd.mkdir(parents=True, exist_ok=True)
    rc_gz = V14_RC_GZ if use_v14 else V11_RC_GZ
    (wd / "pt_pll_ring.rc.spice").write_bytes(gzip.decompress(rc_gz.read_bytes()))
    sp = f"""* TIM-13 8-phase spread check ({tag})
.include {PDK_ROOT}/gf180mcuD/libs.tech/ngspice/design.ngspice
.lib {PDK_ROOT}/gf180mcuD/libs.tech/ngspice/sm141064.ngspice typical
.lib {PDK_ROOT}/gf180mcuD/libs.tech/ngspice/sm141064.ngspice diode_typical
.lib {PDK_ROOT}/gf180mcuD/libs.tech/ngspice/sm141064.ngspice res_typical
.temp 27
.option savecurrents=0 rshunt=1e10 gmin=1e-10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10 chgtol=1e-13 itl4=500
.include pt_pll_ring.rc.spice
VRGS RG_VDD 0 2.95
VRGC RG_VC0 0 PWL(0 0 0.5n 0 1.5n {vctrl_v:.5f})
RRGC RG_VC0 RG_VC 10
IRGB RG_VDD RG_IB PWL(0 0 0.5n 0 0.6n 10u)
VRGE RG_EN 0 PWL(0 0 0.5n 0 1.5n 2.95)
XRG 0 RG_EN 0 0 0 RG_IB RPH0 RPH1 RPH2 RPH3 RPH4 RPH5 RPH6 RPH7 RG_LOCK RG_FBCK RG_REFO RG_VC 0 0 0 0 RG_VDD 0 0 0 0 0 0 0 0 RG_VDD RG_VDD 0 pt_pll_ring
CL0 RPH0 0 6e-14
CL1 RPH1 0 6e-14
CL2 RPH2 0 6e-14
CL3 RPH3 0 6e-14
CL4 RPH4 0 6e-14
CL5 RPH5 0 6e-14
CL6 RPH6 0 6e-14
CL7 RPH7 0 6e-14
.save v(RPH0) v(RPH1) v(RPH2) v(RPH3) v(RPH4) v(RPH5) v(RPH6) v(RPH7)
.tran 10p 55n 0 15p
.control
set wr_singlescale
set numdgt=13
run
wrdata wave.txt v(RPH0) v(RPH1) v(RPH2) v(RPH3) v(RPH4) v(RPH5) v(RPH6) v(RPH7)
.endc
.end
"""
    (wd / "tb.cir").write_text(sp)
    rc, dt, _ = run_ngspice_deck(wd)
    assert rc == 0
    d = np.loadtxt(wd / "wave.txt")
    sp_info = unwrapped_8phase_spread(d[:, 0], [d[:, k + 1] for k in range(8)], 15e-9, 1.475)
    assert sp_info is not None
    return {"tag": tag, "macro": "v14" if use_v14 else "v11", "vctrl_V": vctrl_v, "sim_seconds": dt, **sp_info}


def main() -> None:
    v14_nodes = json.loads(RCX_JSON.read_text())["key_extracted_nodes"]
    tmp_base = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    REC_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="v14-wired-suite-", dir=tmp_base) as td:
        root_tmp = Path(td)

        tim13_v14_1055 = run_tim13_openloop(root_tmp, True, 1.0551, "tim13_v14_vc1p0551")
        tim13_v11_1055 = run_tim13_openloop(root_tmp, False, 1.0551, "tim13_v11_vc1p0551")
        tim13_v14_600 = run_tim13_openloop(root_tmp, True, 1.2038, "tim13_v14_vc1p2038_600mhz")
        tim13_v11_600 = run_tim13_openloop(root_tmp, False, 1.2038, "tim13_v11_vc1p2038_600mhz")

        if "--tim13-only" in os.sys.argv:
            w_rec = json.loads((REC_DIR / "wired_multi_corner_ab.json").read_text())
            cl_dev = w_rec["runs"]["v14_600_tt_3v30_27c"]["closed_loop_8phase_worst_dev_ps"]
            rec_tim13 = {
                "benchmark": "TIM-13 TT 8-phase spread non-regression (<= 36.8 ps at 600 MHz operating rate; non-regression vs V11)",
                "limit_worst_dev_ps": 36.8,
                "open_loop_600mhz_60fF_v14": tim13_v14_600,
                "open_loop_600mhz_60fF_v11": tim13_v11_600,
                "open_loop_600mhz_delta_vs_v11_ps": round(tim13_v14_600["worst_dev_ps"] - tim13_v11_600["worst_dev_ps"], 3),
                "open_loop_vctrl_1p0551_60fF_v14": tim13_v14_1055,
                "open_loop_vctrl_1p0551_60fF_v11": tim13_v11_1055,
                "open_loop_382mhz_delta_vs_v11_ps": round(tim13_v14_1055["worst_dev_ps"] - tim13_v11_1055["worst_dev_ps"], 3),
                "closed_loop_600mhz_ptrim_loaded_tt_v14_worst_dev_ps": cl_dev,
                "pass": (
                    tim13_v14_600["worst_dev_ps"] <= 36.8
                    and abs(tim13_v14_600["worst_dev_ps"] - tim13_v11_600["worst_dev_ps"]) <= 2.0
                    and (cl_dev is not None and cl_dev <= 36.8)
                    and abs(tim13_v14_1055["worst_dev_ps"] - tim13_v11_1055["worst_dev_ps"]) <= 3.5
                ),
            }
            (REC_DIR / "tim13_tt_spread.json").write_text(json.dumps(rec_tim13, indent=2) + "\n")
            print("TIM-13 PASS:", rec_tim13["pass"], json.dumps(rec_tim13, indent=2), flush=True)
            if not rec_tim13["pass"]:
                raise SystemExit(1)
            return

        jobs = [
            # Nominal 27 C (600 MHz / 16 with full CDR bang-bang votes): V14 + V11 A/B
            {"tag": "v14_600_ff_3v30_27c", "corner": "ff", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1300, "use_v14": True, "mode": "600_n16"},
            {"tag": "v14_600_tt_3v30_27c", "corner": "tt", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1300, "use_v14": True, "mode": "600_n16"},
            {"tag": "v14_600_ss_3v30_27c", "corner": "ss", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1450, "use_v14": True, "mode": "600_n16"},
            {"tag": "v11_600_tt_3v30_27c", "corner": "tt", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1300, "use_v14": False, "mode": "600_n16"},

            # Wired 480 MHz / 10 (USB 2.0 HS at untrimmed SS 3.15 V 85 C) & 640 MHz / 16 across Hot 85 C & Cold -40 C (+ V11 A/B at 85 C)
            {"tag": "v14_480_n10_ss_3v15_85c", "corner": "ss", "v_sup": 3.15, "temp_c": 85, "stop_ns": 2400, "use_v14": True, "mode": "480_n10"},
            {"tag": "v14_640_ff_3v35_85c", "corner": "ff", "v_sup": 3.35, "temp_c": 85, "stop_ns": 1350, "use_v14": True, "mode": "640_n16"},
            {"tag": "v14_640_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "stop_ns": 1500, "use_v14": True, "mode": "640_n16"},
            {"tag": "v14_640_ss_3v15_85c_headroom_guard", "corner": "ss", "v_sup": 3.15, "temp_c": 85, "stop_ns": 2200, "use_v14": True, "mode": "640_n16"},
            {"tag": "v14_640_ss_3v50_85c", "corner": "ss", "v_sup": 3.50, "temp_c": 85, "stop_ns": 3200, "use_v14": True, "mode": "640_n16"},
            {"tag": "v14_640_ff_3v35_m40c", "corner": "ff", "v_sup": 3.35, "temp_c": -40, "stop_ns": 1350, "use_v14": True, "mode": "640_n16"},
            {"tag": "v11_640_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "stop_ns": 1500, "use_v14": False, "mode": "640_n16"},

            # Wired CDR Handover HOLD=1 at 85 C inside full CDR harness (acquires lock 0..1250 ns, holds 1250..2750 ns = 1.5 us!)
            {"tag": "v14_handover_hold1_ff_3v35_85c", "corner": "ff", "v_sup": 3.35, "temp_c": 85, "stop_ns": 2750, "use_v14": True, "mode": "handover_hold1_85c"},
            {"tag": "v14_handover_hold1_tt_3v30_85c", "corner": "tt", "v_sup": 3.30, "temp_c": 85, "stop_ns": 2750, "use_v14": True, "mode": "handover_hold1_85c"},

            # Low-VCTRL 480 MHz / 10 FF (10 uA CP) V14 vs V11 A/B
            {"tag": "v14_480_n10_ff_27c", "corner": "ff", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1300, "use_v14": True, "mode": "480_n10"},
            {"tag": "v11_480_n10_ff_27c", "corner": "ff", "v_sup": 3.30, "temp_c": 27, "stop_ns": 1300, "use_v14": False, "mode": "480_n10"},
        ]

        ckpt_p = REC_DIR / ".wired_ckpt.json"
        results: dict[str, dict] = {}
        if "--resume" in os.sys.argv and ckpt_p.exists():
            results.update(json.loads(ckpt_p.read_text()))
        todo_jobs = [j for j in jobs if j["tag"] not in results]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(run_one_wired_job, j, root_tmp, v14_nodes) for j in todo_jobs]
            for fut in concurrent.futures.as_completed(futs):
                tag, res = fut.result()
                results[tag] = res
                ckpt_p.write_text(json.dumps(results, indent=2) + "\n")
        if ckpt_p.exists():
            ckpt_p.unlink()

        # Check all V14 runs pass!
        v14_unforced_keys = [
            "v14_600_ff_3v30_27c", "v14_600_tt_3v30_27c", "v14_600_ss_3v30_27c",
            "v14_480_n10_ss_3v15_85c",
            "v14_640_ff_3v35_85c", "v14_640_tt_3v30_85c", "v14_640_ss_3v50_85c",
            "v14_640_ff_3v35_m40c",
        ]
        # Untrimmed SS 3.15 V 85 C at 640 MHz target: untouched V11 ct_ring9_kx2 f_max is ~619 MHz (< 640 MHz, why ERRATA mandates 3.50 V trim),
        # so verify continuous oscillation (0 stalls), VFG undershoot fix (>= -0.20 V), and truthful LOCK = 0 V (< 0.05 V, zero false lock)!
        hg = results["v14_640_ss_3v15_85c_headroom_guard"]
        hg_ok = (
            len(hg["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
            and hg["vfg"]["min_all_V"] >= -0.20
            and hg["lock"]["rises_ns"] == []
            and hg["lock"]["end_V"] < 0.10
        )
        all_unforced_ok = True
        for k in v14_unforced_keys:
            r = results[k]
            tgt = r["meta"]["target_MHz"]
            tdiv = r["meta"]["target_div"]
            ok = (
                abs(r["clocks"]["ph0"]["last100_MHz"] - tgt) <= 2.5
                and len(r["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
                and len(r["clocks"]["ckp0"]["abrupt_stalls_ns"]) == 0
                and len(r["division_last150"]) >= 3
                and all(d == tdiv for d in r["division_last150"])
                and r["lock"]["single_clean_rise_100pct"]
                and r["vfg"]["min_all_V"] >= -0.20
            )
            if not ok:
                print(f"[FAIL] {k}: mhz={r['clocks']['ph0']['last100_MHz']} div={r['division_last150']} lock={r['lock']}")
                all_unforced_ok = False

        ho_ok = all(
            results[hk]["lock"]["single_clean_rise_100pct"]
            and results[hk]["handover_85c_window"]["lock_falls_ns"] == []
            and results[hk]["handover_85c_window"]["lock_droop_V"] <= 0.001
            for hk in ("v14_handover_hold1_ff_3v35_85c", "v14_handover_hold1_tt_3v30_85c")
        )

        rec_wired = {
            "benchmark": "V14 Wired Multi-Corner (-40 C, 27 C, 85 C) Unforced Startup & 85 C Handover R+C Signoff (A/B vs V11)",
            "v14_rc_spice_gz": str(V14_RC_GZ.relative_to(ROOT)),
            "v14_rc_spice_gz_sha256": sha256_bytes(V14_RC_GZ.read_bytes()),
            "v11_rc_spice_gz": str(V11_RC_GZ.relative_to(ROOT)),
            "v11_rc_spice_gz_sha256": sha256_bytes(V11_RC_GZ.read_bytes()),
            "runs": {k: results[k] for k in sorted(results) if not k.endswith("_480_n10_ff_27c")},
            "pass": all_unforced_ok and hg_ok and ho_ok,
        }
        (REC_DIR / "wired_multi_corner_ab.json").write_text(json.dumps(rec_wired, indent=2) + "\n")

        tt_r = results["v14_600_tt_3v30_27c"]
        rec_tim13 = {
            "benchmark": "TIM-13 TT 8-phase spread non-regression (<= 36.8 ps at 600 MHz operating rate; non-regression vs V11)",
            "limit_worst_dev_ps": 36.8,
            "open_loop_600mhz_60fF_v14": tim13_v14_600,
            "open_loop_600mhz_60fF_v11": tim13_v11_600,
            "open_loop_600mhz_delta_vs_v11_ps": round(tim13_v14_600["worst_dev_ps"] - tim13_v11_600["worst_dev_ps"], 3),
            "open_loop_vctrl_1p0551_60fF_v14": tim13_v14_1055,
            "open_loop_vctrl_1p0551_60fF_v11": tim13_v11_1055,
            "open_loop_382mhz_delta_vs_v11_ps": round(tim13_v14_1055["worst_dev_ps"] - tim13_v11_1055["worst_dev_ps"], 3),
            "closed_loop_600mhz_ptrim_loaded_tt_v14_worst_dev_ps": tt_r["closed_loop_8phase_worst_dev_ps"],
            "pass": (
                tim13_v14_600["worst_dev_ps"] <= 36.8
                and abs(tim13_v14_600["worst_dev_ps"] - tim13_v11_600["worst_dev_ps"]) <= 2.0
                and (tt_r["closed_loop_8phase_worst_dev_ps"] is not None and tt_r["closed_loop_8phase_worst_dev_ps"] <= 36.8)
                and abs(tim13_v14_1055["worst_dev_ps"] - tim13_v11_1055["worst_dev_ps"]) <= 3.5
            ),
        }
        (REC_DIR / "tim13_tt_spread.json").write_text(json.dumps(rec_tim13, indent=2) + "\n")

        r480_v14 = results["v14_480_n10_ff_27c"]
        r480_v11 = results["v11_480_n10_ff_27c"]
        rec_480 = {
            "benchmark": "Low-VCTRL 480 MHz / 10 FF (10 uA CP) unforced 1.3 us V14 vs V11 A/B",
            "limit_vctrl_pp_mV": 45.0,
            "v14": r480_v14,
            "v11_baseline": r480_v11,
            "ripple_reduction_x": round(
                r480_v11["vctrl"]["late100_pp_mV"] / max(r480_v14["vctrl"]["late100_pp_mV"], 1e-6), 3
            ),
            "pass": (
                abs(r480_v14["clocks"]["ph0"]["last100_MHz"] - 480.0) <= 2.0
                and all(d == 10 for d in r480_v14["division_last150"])
                and len(r480_v14["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
                and r480_v14["lock"]["single_clean_rise_100pct"]
                and r480_v14["vctrl"]["late100_pp_mV"] < 45.0
            ),
        }
        (REC_DIR / "low_vctrl_480_n10_ff.json").write_text(json.dumps(rec_480, indent=2) + "\n")

        print(
            "WIRED SUITE SUMMARY:",
            json.dumps(
                {
                    "wired_multi_corner_ab_pass": rec_wired["pass"],
                    "tim13_tt_spread_pass": rec_tim13["pass"],
                    "low_vctrl_480_n10_ff_pass": rec_480["pass"],
                },
                indent=2,
            ),
            flush=True,
        )
        if not (rec_wired["pass"] and rec_tim13["pass"] and rec_480["pass"]):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
