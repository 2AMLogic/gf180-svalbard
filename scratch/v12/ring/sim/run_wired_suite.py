#!/usr/bin/env python3
"""V12 Wired R+C Signoff Suite on actual GDS-extracted scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz:
  1. wired_600_unforced.json : 600 MHz / 16 unforced 1.3 us across FF, TT, SS (+ V11 ripple comparison)
  2. tim13_tt_spread.json    : TIM-13 TT 8-phase spread non-regression (<= 36.8 ps) on open-loop v9 cal & closed-loop 600 MHz
  3. low_vctrl_480_n10_ff.json: Low-VCTRL 480 MHz / 10 FF (10 uA CP) V12 vs V11 R+C comparison (< 45 mV pp vs ~68.1 mV pp)
  4. cold_filter_ff_m40c.json: Cold-filter stress FF -40 C unforced 1.3 us (0 stalls)
  5. lock_controls.json      : Four TT lock-detector controls:
       (a) Cycle-slipping unlocked (664.5 vs 600 MHz TT) -> 0.0% LOCK (rises = [])
       (b) Cold HOLD = 1 unlocked (t = 0..1.3 us)        -> 0.0% LOCK (rises = [])
       (c) Post-lock HOLD = 1 CDR handover (950..1600 ns)-> 100.0% LOCK retained (falls = [])
       (d) Post-lock cycle-slip (VCTRL forced at 950 ns) -> LOCK falls and stays 0 (XLKP keeper releases)

Enforces OMP_NUM_THREADS=1 and max_workers=2 concurrent ngspice jobs.
"""
import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ECO_DIR = HERE.parent / "eco"
REC_DIR = HERE.parent / "records"
V12_RC_GZ = ECO_DIR / "pll_ring_v12.rc.spice.gz"
V11_RC_GZ = ROOT / "scratch/v11/floor/vf.rc.spice.gz"
V10_WE = ROOT / "scratch/v10/wired-enable"
V11_RUNS = ROOT / "scratch/v11/ring/runs"
V11_PEER = ROOT / "scratch/v11/peer"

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
        after_mask = tm >= (first_rise + 0.5)
        falls_after = falls[falls > first_rise].tolist()
        sustained_pct = float(100.0 * np.mean(ym[after_mask] >= th)) if np.any(after_mask) else 100.0
        min_after_rise = float(np.min(ym[after_mask])) if np.any(after_mask) else float(ym[-1])
    else:
        first_rise = None
        falls_after = []
        sustained_pct = 0.0
        min_after_rise = None
    return {
        "threshold_V": round(th, 4),
        "rises_ns": [round(float(x), 4) for x in rises],
        "falls_after_rise_ns": [round(float(x), 4) for x in falls_after],
        "first_rise_ns": round(first_rise, 4) if first_rise is not None else None,
        "sustained_pct_after_rise": round(sustained_pct, 4),
        "duty_after_22ns_pct": round(duty_total_pct, 4),
        "min_after_rise_V": round(min_after_rise, 4) if min_after_rise is not None else None,
        "end_V": round(float(v_lock[-1]), 4),
        "single_clean_rise_100pct": (len(rises) == 1 and len(falls_after) == 0 and sustained_pct == 100.0),
    }


def build_wired_deck(
    wd: Path,
    corner: str,
    stop_ns: int = 1300,
    use_v12: bool = True,
    temp_c: int = 27,
    mode: str = "600_n16",
    rc_gz: Path | None = None,
) -> tuple[Path, list[str], dict]:
    """Build unforced Wired R+C deck in wd. `rc_gz` overrides the pt_pll_ring extracted netlist
    (default: the V12 ECO, or V11 when use_v12 is false)."""
    base_name = "kx2L-" + ("ffa" if corner == "ff" else corner)
    src = (V11_RUNS / base_name / "tb.cir").read_text()

    rc_gz = rc_gz if rc_gz is not None else (V12_RC_GZ if use_v12 else V11_RC_GZ)
    rc_bytes = gzip.decompress(rc_gz.read_bytes())
    (wd / "pt_pll_ring.rc.spice").write_bytes(rc_bytes)
    for k in ("cdr.rcfix.spice", "ptrim.ext.spice", "slicer.ext.spice"):
        (wd / k).write_bytes(gzip.decompress((V10_WE / (k + ".gz")).read_bytes()))

    if use_v12:
        vfg_node = "xpll.a_9350_79612#"
        lk_node = "xpll.a_1200_91220.n0"
        enb_node = "xpll.xhf.enb.n0"
        holds_node = "xpll.xhf.q.t0"
    else:
        vfg_node = "xpll.a_9000_79468#"
        lk_node = "lock"
        enb_node = "xpll.xhf.enb.t11"
        holds_node = "xpll.xhf.q.t3"

    extra_vecs = [
        "v(enr)",
        f"v({holds_node})",
        f"v({enb_node})",
        f"v({vfg_node})",
        f"v({lk_node})",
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

    lines = []
    for line in src.splitlines():
        line = line.replace("/foss/pdks/gf180mcuD", f"{PDK_ROOT}/gf180mcuD")
        if line.startswith((".ic ", "VPC ", "VPRE ", "SPRE ", ".model swpre ")):
            continue
        if line.startswith(".option temp="):
            line = f".option temp={temp_c} gmin=1e-12 reltol=1e-3"
        if line.startswith(".option method="):
            line = ".option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10"

        if mode.startswith("postlock_cycleslip_vctrl_"):
            # Lock normally on the PFD (HOLD = 0, VVEN = 0) until 950 ns, then force VCTRL to the
            # cycle-slip voltage: LOCK must still fall once the PFD cycle-slips (the XLKP keeper
            # must not stall the release of a lock that was already indicated).
            vc_val = float(mode.split("_")[-1])
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
            if line.startswith("XPLL "):
                lines.append(f"VFORCELK vctrl_force 0 PWL(0 0 950n 0 962n {vc_val:.5f})")
                lines.append("RFORCELK vctrl_force vctrl 1")
        elif mode == "480_n10":
            # 48.0 MHz reference (period 20.833333 ns, high 10.216667 ns), N10=vreg, pure PFD loop (VVEN=0)
            if line.startswith("VREF "):
                line = "VREF refs 0 PULSE(0 3.3 5n 200p 200p 1.021667e-08 2.083333e-08)"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
            if line.startswith("XPLL "):
                # Ports: refp enr N4 N8 holdp ribias ph0..ph7 lock fbck refo vctrl N5 N10 KP0 KP1 KP2 ...
                line = line.replace(" vctrl 0 0 0 0 vreg ", " vctrl 0 vreg 0 0 0 ")
        elif mode == "cold_hold1":
            # Cold HOLD=1 from t=0: VPFD pfd=0 puts pt_cdr in CDR mode (holdp=2.95 V -> HOLD=1), VVEN=0
            if line.startswith("VPFD "):
                line = "VPFD pfd 0 0"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
        elif mode == "handover_hold1":
            # Acquire lock 0..950 ns (VPFD=3.3 -> HOLD=0), then assert HOLD=1 at 950 ns through 1600 ns!
            if line.startswith("VPFD "):
                line = "VPFD pfd 0 PWL(0 3.3 950n 3.3 951n 0)"
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
        elif mode.startswith("cycleslip_vctrl_"):
            # Force VCTRL to exact voltage producing 664.5 MHz VCO against 37.5 MHz (600/16) REF
            vc_val = float(mode.split("_")[-1])
            if line.startswith("VVEN "):
                line = "VVEN ven 0 0"
            if line.startswith("XPLL "):
                lines.append(f"VFORCELK vctrl_force 0 PWL(0 0 10n 0 22n {vc_val:.5f})")
                lines.append("RFORCELK vctrl_force vctrl 1")

        if line.startswith((".save ", "wrdata ")):
            line = line + extra_str
        line = line.replace(" 300n 0 4p uic", f" {stop_ns}n 0 20p")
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
        "stop_ns": stop_ns,
        "mode": mode,
        "use_v12": use_v12,
        "rc_source": rc_gz.name,
        "rc_gz_sha256": sha256_bytes(rc_gz.read_bytes()),
        "rc_uncompressed_sha256": sha256_bytes(rc_bytes),
        "tb_sha256": sha256_bytes(tb.read_bytes()),
        "probes": {"vfg": vfg_node, "lk": lk_node, "enb": enb_node, "holds": holds_node},
    }
    return tb, col_names, meta


def run_ngspice_deck(wd: Path) -> tuple[int, float, str]:
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    t0 = time.time()
    log_p = wd / "tb.cir.log"
    with open(log_p, "w") as lf:
        p = subprocess.run(
            [NGSPICE, "-b", "tb.cir"],
            cwd=str(wd),
            stdout=lf,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
    log = log_p.read_text(errors="replace")
    if p.returncode != 0 or any(k in log.lower() for k in ("aborted", "timestep too small", "singular matrix")):
        tb_p = wd / "tb.cir"
        txt = tb_p.read_text()
        if ".options klu" in txt:
            tb_p.write_text(txt.replace(".options klu", ".options sparse"))
            with open(log_p, "w") as lf:
                p = subprocess.run(
                    [NGSPICE, "-b", "tb.cir"],
                    cwd=str(wd),
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
                )
            log = log_p.read_text(errors="replace")
    dt = round(time.time() - t0, 2)
    return p.returncode, dt, log


def analyze_wired_run(wd: Path, col_names: list[str], meta: dict) -> dict:
    log = (wd / "tb.cir.log").read_text()
    assert "Simulation executed" in log or "ngspice-" in log, f"ngspice failed in {wd}:\n{log[-1500:]}"
    for bad in ("aborted", "Error:", "no such vector", "timestep too small"):
        assert bad.lower() not in log.lower(), f"ngspice error ({bad}) in {wd}:\n{log[-1500:]}"

    a = np.loadtxt(wd / "tran.txt")
    t = a[:, 0] * 1e9
    stop = meta["stop_ns"]
    assert t[0] < 0.001 and abs(t[-1] - stop) < 0.001 and np.isfinite(a).all()
    x = dict(zip(col_names, a[:, 1:].T, strict=True))

    edges = {}
    clk_stats = {}
    for name, rail in [("ph0", 2.95), ("ckp0", 3.3), ("fbck", 2.95), ("refp", 2.95)]:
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
            "gaps_over_5ns": int(np.sum(periods > 5.0)),
            "abrupt_stalls_ns": [round(float(v), 4) for v in e[abrupt]],
            "last150_MHz": round(float(1000.0 / np.mean(np.diff(late))), 4) if len(late) > 1 else None,
            "last100_MHz": round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
        }

    fb_late = edges["fbck"][edges["fbck"] >= stop - 150.0]
    div_counts = np.diff(np.searchsorted(edges["ph0"], fb_late)).tolist() if len(fb_late) > 1 else []

    vc = x["v(vctrl)"]
    vc_late100 = vc[t >= stop - 100.0]
    vc_late150 = vc[t >= stop - 150.0]
    vc_1100_1200 = vc[(t >= 1100.0) & (t <= 1200.0)] if stop >= 1200 else vc_late100

    vfg = x[f"v({meta['probes']['vfg']})"]
    lk_v = x[f"v({meta['probes']['lk']})"]
    holds_v = x[f"v({meta['probes']['holds']})"]
    lock_v = x["v(lock)"]

    # Unwrapped cycle-by-cycle closed-loop 8-phase spread in last 100 ns
    sp_cl = unwrapped_8phase_spread(a[:, 0], [x[f"v(ph{k})"] for k in range(8)], (stop - 100.0) * 1e-9, 1.475)
    ph_spread_ps = sp_cl["worst_dev_ps"] if sp_cl else None

    out = {
        "meta": meta,
        "rows": int(len(t)),
        "max_step_ps": round(float(np.max(np.diff(t)) * 1000.0), 3),
        "clocks": clk_stats,
        "division_last150": div_counts,
        "vctrl": {
            "min_after_22ns_V": round(float(np.min(vc[t >= 22.0])), 4),
            "max_after_22ns_V": round(float(np.max(vc[t >= 22.0])), 4),
            "end_V": round(float(vc[-1]), 4),
            "late100_min_V": round(float(np.min(vc_late100)), 4),
            "late100_max_V": round(float(np.max(vc_late100)), 4),
            "late100_pp_mV": round(float((np.max(vc_late100) - np.min(vc_late100)) * 1000.0), 3),
            "late150_pp_mV": round(float((np.max(vc_late150) - np.min(vc_late150)) * 1000.0), 3),
            "window_1100_1200_pp_mV": round(float((np.max(vc_1100_1200) - np.min(vc_1100_1200)) * 1000.0), 3),
        },
        "vfg": {
            "min_all_V": round(float(np.min(vfg)), 4),
            "min_after_22ns_V": round(float(np.min(vfg[t >= 22.0])), 4),
            "max_after_22ns_V": round(float(np.max(vfg[t >= 22.0])), 4),
            "late100_pp_mV": round(float((np.max(vfg[t >= stop - 100.0]) - np.min(vfg[t >= stop - 100.0])) * 1000.0), 3),
            "end_V": round(float(vfg[-1]), 4),
        },
        "lk_integrator": {
            "min_after_22ns_V": round(float(np.min(lk_v[t >= 22.0])), 4),
            "max_after_22ns_V": round(float(np.max(lk_v[t >= 22.0])), 4),
            "end_V": round(float(lk_v[-1]), 4),
        },
        "holds": {
            "initial_V": round(float(holds_v[0]), 4),
            "at_500ns_V": round(float(np.interp(500.0, t, holds_v)), 4),
            "end_V": round(float(holds_v[-1]), 4),
        },
        "lock": lock_metrics(t, lock_v, 2.95, 22.0),
        "closed_loop_8phase_worst_dev_ps": ph_spread_ps,
    }
    if meta["mode"] == "handover_hold1":
        # Explicitly evaluate LOCK and LK during the 960..1600 ns post-HOLD=1 CDR handover window
        m_ho = t >= 960.0
        out["handover_window_960_1600ns"] = {
            "holds_min_V": round(float(np.min(holds_v[t >= 990.0])), 4),
            "lk_min_V": round(float(np.min(lk_v[m_ho])), 4),
            "lk_end_V": round(float(lk_v[-1]), 4),
            "lock_min_V": round(float(np.min(lock_v[m_ho])), 4),
            "lock_sustained_pct": round(float(100.0 * np.mean(lock_v[m_ho] >= 1.475)), 4),
            "lock_falls_ns": [round(float(v), 4) for v in crossings(t[m_ho], lock_v[m_ho], 1.475, "fall")],
        }
    if meta["mode"].startswith("postlock_cycleslip_vctrl_"):
        # LOCK and LK after the 962 ns VCTRL force: the keeper must let a stale LOCK fall
        m_sl = t >= 1000.0
        out["postlock_slip_window_1000_1600ns"] = {
            "lk_max_V": round(float(np.max(lk_v[m_sl])), 4),
            "lk_min_V": round(float(np.min(lk_v[m_sl])), 4),
            "lk_end_V": round(float(lk_v[-1]), 4),
            "lock_max_V": round(float(np.max(lock_v[m_sl])), 4),
            "lock_sustained_pct": round(float(100.0 * np.mean(lock_v[m_sl] >= 1.475)), 4),
        }
    return out


def run_one_wired_job(spec: dict, root_tmp: Path) -> tuple[str, dict]:
    tag = spec["tag"]
    wd = root_tmp / tag
    wd.mkdir(parents=True, exist_ok=True)
    _, cols, meta = build_wired_deck(
        wd,
        corner=spec["corner"],
        stop_ns=spec.get("stop_ns", 1300),
        use_v12=spec.get("use_v12", True),
        temp_c=spec.get("temp_c", 27),
        mode=spec.get("mode", "600_n16"),
    )
    rc, dt, _ = run_ngspice_deck(wd)
    assert rc == 0, f"{tag} exited with {rc}"
    res = analyze_wired_run(wd, cols, meta)
    res["sim_seconds"] = dt
    print(
        f"[DONE {tag}] {dt:.1f}s | PH0={res['clocks']['ph0']['last100_MHz']} MHz | "
        f"div={res['division_last150']} | stalls={len(res['clocks']['ph0']['abrupt_stalls_ns'])} | "
        f"VCTRL_pp={res['vctrl']['late100_pp_mV']} mV | LOCK_rises={res['lock']['rises_ns']} "
        f"falls={res['lock']['falls_after_rise_ns']} sust={res['lock']['sustained_pct_after_rise']}%",
        flush=True,
    )
    return tag, res


def run_tim13_openloop(root_tmp: Path, use_v12: bool, vctrl_v: float, tag: str) -> dict:
    """Exact scratch/v9/tim13/tb_q_pll_ring_core.v9.sp + ana.py protocol on pt_pll_ring R+C."""
    wd = root_tmp / tag
    wd.mkdir(parents=True, exist_ok=True)
    rc_gz = V12_RC_GZ if use_v12 else V11_RC_GZ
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
* pt_pll_ring 34 ports: REF EN N4 N8 HOLD IBIAS PH0..PH7 LOCK FBCK REFO ATB_VCTRL N5 N10 KP0 KP1 KP2 FU0..FU3 FD0..FD3 BAND VDD VSS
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
    return {
        "tag": tag,
        "use_v12": use_v12,
        "vctrl_V": vctrl_v,
        "sim_seconds": dt,
        **sp_info,
    }


def calibrate_vctrl_for_664p5_tt(root_tmp: Path) -> float:
    """Quick 2-point 45 ns TT calibration on actual pll_ring_v12.rc.spice to hit 664.5 MHz."""
    r1 = run_tim13_openloop(root_tmp, True, 1.2600, "cal_664_a")
    r2 = run_tim13_openloop(root_tmp, True, 1.3200, "cal_664_b")
    f1, f2 = r1["freq_MHz"], r2["freq_MHz"]
    vc = 1.2600 + (664.5 - f1) * (1.3200 - 1.2600) / (f2 - f1)
    r3 = run_tim13_openloop(root_tmp, True, vc, "cal_664_c")
    vc_fine = vc + (664.5 - r3["freq_MHz"]) * (1.3200 - 1.2600) / (f2 - f1)
    print(f"[CAL 664.5 MHz TT] f(1.26)={f1} MHz, f(1.32)={f2} MHz, f({vc:.4f})={r3['freq_MHz']} MHz -> vc={vc_fine:.5f} V", flush=True)
    return round(vc_fine, 5)


def v11_wired_ff_baseline() -> dict:
    tz = V11_PEER / "ff-unforced-long/tran.txt.gz"
    a = np.loadtxt(gzip.open(tz, "rb"))
    t = a[:, 0] * 1e9
    vc = a[:, 6]
    late = vc[t >= 1100.0]
    return {
        "source": "scratch/v11/peer/ff-unforced-long/tran.txt.gz",
        "window_1100_1200_min_V": round(float(np.min(late)), 4),
        "window_1100_1200_max_V": round(float(np.max(late)), 4),
        "window_1100_1200_pp_mV": round(float((np.max(late) - np.min(late)) * 1000.0), 3),
    }


def lock_control_jobs(cold_slip_mode: str, postlock_slip_mode: str) -> list[dict]:
    """The four TT lock-detector controls of records/lock_controls.json (one dict per `run_one_wired_job`)."""
    return [
        {"tag": "ctrl_cycleslip_664p5_tt", "corner": "tt", "stop_ns": 1300, "use_v12": True, "mode": cold_slip_mode},
        {"tag": "ctrl_cold_hold1_tt", "corner": "tt", "stop_ns": 1300, "use_v12": True, "mode": "cold_hold1"},
        {"tag": "ctrl_postlock_hold1_tt", "corner": "tt", "stop_ns": 1600, "use_v12": True, "mode": "handover_hold1"},
        {"tag": "ctrl_postlock_cycleslip_tt", "corner": "tt", "stop_ns": 1600, "use_v12": True, "mode": postlock_slip_mode},
    ]


def lock_control_record(results: dict[str, dict], benchmark: str) -> dict:
    """Assemble (and grade) the four lock-detector controls from run results keyed by tag."""
    c_slip = results["ctrl_cycleslip_664p5_tt"]
    c_hold0 = results["ctrl_cold_hold1_tt"]
    c_ho = results["ctrl_postlock_hold1_tt"]
    c_rel = results["ctrl_postlock_cycleslip_tt"]
    rec_ctrl = {
        "benchmark": benchmark,
        "a_cycleslip_664p5_vs_600_tt": c_slip,
        "b_cold_hold1_unlocked_tt": c_hold0,
        "c_postlock_hold1_handover_tt": c_ho,
        "d_postlock_cycleslip_664p5_tt": c_rel,
        "pass": (
            c_slip["lock"]["rises_ns"] == []
            and c_slip["lock"]["duty_after_22ns_pct"] == 0.0
            and c_hold0["lock"]["rises_ns"] == []
            and c_hold0["lock"]["duty_after_22ns_pct"] == 0.0
            and c_ho["lock"]["single_clean_rise_100pct"]
            and c_ho["handover_window_960_1600ns"]["lock_sustained_pct"] == 100.0
            and c_ho["handover_window_960_1600ns"]["lock_falls_ns"] == []
            and len(c_rel["lock"]["rises_ns"]) == 1
            and c_rel["lock"]["first_rise_ns"] < 950.0
            and len(c_rel["lock"]["falls_after_rise_ns"]) >= 1
            and c_rel["lock"]["falls_after_rise_ns"][0] > 962.0
            and c_rel["postlock_slip_window_1000_1600ns"]["lock_sustained_pct"] == 0.0
            and c_rel["postlock_slip_window_1000_1600ns"]["lk_max_V"] < 0.90
        ),
    }
    return rec_ctrl


def main() -> None:
    tmp_base = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    REC_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="v12-ring-wired-suite-", dir=tmp_base) as td:
        root_tmp = Path(td)

        # 1. Fast TIM-13 open-loop checks + 664.5 MHz TT VCTRL calibration (~10s total)
        tim13_v12_1055 = run_tim13_openloop(root_tmp, True, 1.0551, "tim13_v12_vc1p0551")
        tim13_v11_1055 = run_tim13_openloop(root_tmp, False, 1.0551, "tim13_v11_vc1p0551")
        tim13_v12_600 = run_tim13_openloop(root_tmp, True, 1.2038, "tim13_v12_vc1p2038_600mhz")
        vc_664p5 = calibrate_vctrl_for_664p5_tt(root_tmp)

        # 2. Schedule all 10 full Wired R+C transient runs with STRICT max_workers=2!
        jobs = [
            {"tag": "wired_600_ff", "corner": "ff", "stop_ns": 1300, "use_v12": True, "mode": "600_n16"},
            {"tag": "wired_600_tt", "corner": "tt", "stop_ns": 1300, "use_v12": True, "mode": "600_n16"},
            {"tag": "wired_600_ss", "corner": "ss", "stop_ns": 1300, "use_v12": True, "mode": "600_n16"},
            {"tag": "low_vctrl_480_n10_ff_v12", "corner": "ff", "stop_ns": 1300, "use_v12": True, "mode": "480_n10"},
            {"tag": "low_vctrl_480_n10_ff_v11", "corner": "ff", "stop_ns": 1300, "use_v12": False, "mode": "480_n10"},
            {"tag": "cold_ff_m40c", "corner": "ff", "stop_ns": 1300, "use_v12": True, "temp_c": -40, "mode": "600_n16"},
        ] + lock_control_jobs(f"cycleslip_vctrl_{vc_664p5}", f"postlock_cycleslip_vctrl_{vc_664p5}")

        results: dict[str, dict] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(run_one_wired_job, j, root_tmp) for j in jobs]
            for fut in concurrent.futures.as_completed(futs):
                tag, res = fut.result()
                results[tag] = res

        # --- Write Record 1: wired_600_unforced.json ---
        v11_ff = v11_wired_ff_baseline()
        ff_r, tt_r, ss_r = results["wired_600_ff"], results["wired_600_tt"], results["wired_600_ss"]
        ff_ripple_ratio = round(v11_ff["window_1100_1200_pp_mV"] / max(ff_r["vctrl"]["late100_pp_mV"], 1e-6), 3)
        rec_600 = {
            "benchmark": "Wired 600 MHz / 16 unforced 1.3 us (FF, TT, SS) on GDS-extracted pll_ring_v12.rc.spice.gz",
            "v11_ff_baseline": v11_ff,
            "ff_vctrl_total_pp_improvement_x": ff_ripple_ratio,
            "ff_floor_fight_excess_above_tt_eliminated": ff_r["vctrl"]["late100_pp_mV"] <= tt_r["vctrl"]["late100_pp_mV"],
            "corners": {"ff": ff_r, "tt": tt_r, "ss": ss_r},
            "pass": (
                all(
                    abs(r["clocks"]["ph0"]["last100_MHz"] - 600.0) <= 2.0
                    and len(r["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
                    and len(r["clocks"]["ckp0"]["abrupt_stalls_ns"]) == 0
                    and all(d == 16 for d in r["division_last150"])
                    and len(r["division_last150"]) >= 3
                    and r["lock"]["single_clean_rise_100pct"]
                    for r in (ff_r, tt_r, ss_r)
                )
                and ff_r["vctrl"]["late100_pp_mV"] < v11_ff["window_1100_1200_pp_mV"]
                and ff_r["vctrl"]["late100_pp_mV"] <= tt_r["vctrl"]["late100_pp_mV"]
            ),
        }
        (REC_DIR / "wired_600_unforced.json").write_text(json.dumps(rec_600, indent=2) + "\n")

        # --- Write Record 2: tim13_tt_spread.json ---
        rec_tim13 = {
            "benchmark": "TIM-13 TT 8-phase spread non-regression (<= 36.8 ps at 600 MHz operating rate; non-regression vs V11 at 382.6 MHz)",
            "limit_worst_dev_ps": 36.8,
            "open_loop_vctrl_1p0551_60fF_v12": tim13_v12_1055,
            "open_loop_vctrl_1p0551_60fF_v11": tim13_v11_1055,
            "open_loop_600mhz_60fF_v12": tim13_v12_600,
            "closed_loop_600mhz_ptrim_loaded_tt_v12_worst_dev_ps": tt_r["closed_loop_8phase_worst_dev_ps"],
            "pass": (
                tim13_v12_600["worst_dev_ps"] <= 36.8
                and (tt_r["closed_loop_8phase_worst_dev_ps"] is not None and tt_r["closed_loop_8phase_worst_dev_ps"] <= 36.8)
                and abs(tim13_v12_1055["worst_dev_ps"] - tim13_v11_1055["worst_dev_ps"]) <= 2.0
            ),
        }
        (REC_DIR / "tim13_tt_spread.json").write_text(json.dumps(rec_tim13, indent=2) + "\n")

        # --- Write Record 3: low_vctrl_480_n10_ff.json ---
        r480_v12 = results["low_vctrl_480_n10_ff_v12"]
        r480_v11 = results["low_vctrl_480_n10_ff_v11"]
        rec_480 = {
            "benchmark": "Low-VCTRL 480 MHz / 10 FF (10 uA CP) unforced 1.3 us",
            "limit_vctrl_pp_mV": 45.0,
            "v12": r480_v12,
            "v11_baseline": r480_v11,
            "ripple_reduction_x": round(
                r480_v11["vctrl"]["late100_pp_mV"] / max(r480_v12["vctrl"]["late100_pp_mV"], 1e-6), 3
            ),
            "pass": (
                abs(r480_v12["clocks"]["ph0"]["last100_MHz"] - 480.0) <= 2.0
                and all(d == 10 for d in r480_v12["division_last150"])
                and len(r480_v12["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
                and r480_v12["lock"]["single_clean_rise_100pct"]
                and r480_v12["vctrl"]["late100_pp_mV"] < 45.0
            ),
        }
        (REC_DIR / "low_vctrl_480_n10_ff.json").write_text(json.dumps(rec_480, indent=2) + "\n")

        # --- Write Record 4: cold_filter_ff_m40c.json ---
        rcold = results["cold_ff_m40c"]
        rec_cold = {
            "benchmark": "Cold-filter stress FF -40 C unforced 1.3 us",
            "result": rcold,
            "pass": (
                len(rcold["clocks"]["ph0"]["abrupt_stalls_ns"]) == 0
                and len(rcold["clocks"]["ckp0"]["abrupt_stalls_ns"]) == 0
                and abs(rcold["clocks"]["ph0"]["last100_MHz"] - 600.0) <= 2.5
                and rcold["lock"]["single_clean_rise_100pct"]
            ),
        }
        (REC_DIR / "cold_filter_ff_m40c.json").write_text(json.dumps(rec_cold, indent=2) + "\n")

        # --- Write Record 5: lock_controls.json ---
        rec_ctrl = lock_control_record(
            results,
            "Four Lock-Detector Controls on GDS-extracted pll_ring_v12.rc.spice.gz (TT): cold cycle-slip, "
            "cold HOLD, post-lock HOLD hand-over, post-lock cycle-slip release",
        )
        (REC_DIR / "lock_controls.json").write_text(json.dumps(rec_ctrl, indent=2) + "\n")

        summary = {
            "wired_600_unforced_pass": rec_600["pass"],
            "ff_vctrl_ripple_improvement_x": ff_ripple_ratio,
            "tim13_tt_spread_pass": rec_tim13["pass"],
            "low_vctrl_480_n10_ff_pass": rec_480["pass"],
            "cold_filter_ff_m40c_pass": rec_cold["pass"],
            "lock_controls_pass": rec_ctrl["pass"],
        }
        print("WIRED SUITE SUMMARY:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
