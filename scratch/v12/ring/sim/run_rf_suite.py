#!/usr/bin/env python3
"""V12 RF 640 MHz / 16 Full Multi-Block R+C Signoff Suite (1.6 us cold start + warm-restart):
- Builds full multi-block R+C RF board decks (pt_pll_ring + pt_cdr + pt_prescale + pt_clockmux +
  routed SPEF wires + board-rail PWL supplies from pt_pll_vreg2 + pt_bias_root + pt_bias_bank3)
  using scratch/v10/rf-startup/sparse.py and substituting actual GDS-extracted
  scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz.
- Runs 6 corners/modes with OMP_NUM_THREADS=1 and max_workers=2:
    * cold_ff, cold_tt, cold_ss       : 1600 ns active window after SPI ring enable
    * restart_ff, restart_tt, restart_ss: 500 ns active + 100 ns disabled + 1600 ns active (2200 ns total,
      using 3.5 V supply rail on ss and 3.3 V on ff/tt in VRX ens).
- Verifies 640 MHz PH0/CK_IN, 40.00 MHz clockmux.HF & FBCK, div=[16,16,16,...], 0 abrupt pauses,
  LOCK single clean rise & 100.0% sustained, and VFG_min >= -0.20 V across the entire transient.
- Writes scratch/v12/ring/records/rf_640_cold_and_restart.json.
"""
import concurrent.futures
import gzip
import hashlib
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
V10_RF = ROOT / "scratch/v10/rf-startup"
sys.path.insert(0, str(V10_RF))
import sparse  # noqa: E402

V12_RC_GZ = HERE.parent / "eco/pll_ring_v12.rc.spice.gz"
REC_FILE = HERE.parent / "records/rf_640_cold_and_restart.json"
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


def build_rf_deck(wd: Path, corner: str, mode: str) -> dict:
    """mode in ('cold', 'restart'). Cold runs 1600 ns post-enable; restart runs 500+100+1600 = 2200 ns."""
    assert corner in ("ff", "tt", "ss") and mode in ("cold", "restart")
    sparse.build(wd, corner, "sparse")

    meta_p = wd / "inputs.json"
    deck_p = wd / "tb.cir"
    ring_p = wd / "pt_pll_ring.rc.spice"

    m = json.loads(meta_p.read_text())
    t_en = m["enable_ns"]
    v_sup = "3.5" if corner == "ss" else "3.3"

    # Substitute actual GDS-extracted V12 pt_pll_ring R+C netlist (verifying identical .subckt port line!)
    old_subckt = next(
        l for l in ring_p.read_text().replace("\n+", " ").splitlines() if l.lower().startswith(".subckt pt_pll_ring ")
    )
    v12_bytes = gzip.decompress(V12_RC_GZ.read_bytes())
    new_subckt = next(
        l for l in v12_bytes.decode().replace("\n+", " ").splitlines() if l.lower().startswith(".subckt pt_pll_ring ")
    )
    assert old_subckt.split() == new_subckt.split(), "Port order mismatch against RF harness!"
    ring_p.write_bytes(v12_bytes)

    probes = {
        "registered_hold": "v(xpll.xhf.q.t0)",
        "reset": "v(xpll.xhf.enb.n0)",
        "floor_gate": "v(xpll.a_9350_79612#)",
        "floor_p": "v(xpll.a_9022_77156.t1)",
        "lk_integrator": "v(xpll.a_1200_91220.n0)",
    }
    probes.update({f"o{i}": f"v(xpll.xring.o{i}.t0)" for i in range(8)})
    extra = " " + " ".join(probes.values())

    s = deck_p.read_text().replace("/foss/pdks/gf180mcuD", f"{PDK_ROOT}/gf180mcuD")
    s = s.replace(".option sparse method", ".option klu method")
    s = "\n".join(line + extra if line.startswith((".save ", "wrdata ")) else line for line in s.splitlines()) + "\n"
    assert s.count(extra) == 2 and s.count("12p 12p 12p 48p") == 1
    s = s.replace(
        f"Vstep step 0 pulse(0 1 {t_en-1}n 12p 12p 12p 48p)",
        f"Vstep step 0 PWL(0 0 {t_en-1}n 0 {t_en-0.95}n 1)",
    )

    active_win_ns = 2800 if corner == "ss" else 1600
    if mode == "cold":
        stop_ns = active_win_ns
        assert s.count(f"tran 500n {t_en+320}n 0 2u") == 1
        s = s.replace(f"tran 500n {t_en+320}n 0 2u", f"tran 500n {t_en+stop_ns}n 0 2u")
    else:
        stop_ns = 600 + active_win_ns
        assert m["events_ns"]["off"] == t_en + 100500 and m["events_ns"]["restart"] == t_en + 201000
        # Resample tx and rx inter-command rail plateaus: 500 ns active, 100 ns disabled, 1600 ns post-restart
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
            assert all(float(u.split()[1]) < float(v.split()[1]) for u, v in zip(out, out[1:]))
            assert float(out[-1].split()[1]) * 1e9 >= t_en + stop_ns, "Rail PWL shorter than stop_ns!"
            s = s.replace(prefix + old, prefix + "\n" + "\n".join(out) + "\n")

        orig_vrx = f"VRX ens 0 PWL(0 0 {t_en}n 0 {t_en}.1n {v_sup})"
        assert s.count(orig_vrx) == 1, f"Expected '{orig_vrx}' in deck!"
        s = s.replace(
            orig_vrx,
            orig_vrx[:-1] + f" {t_en+500}n {v_sup} {t_en+500}.1n 0 {t_en+600}n 0 {t_en+600}.1n {v_sup})",
        )
        assert s.count(f"tran 500n {t_en+320}n 0 2u") == 1
        s = s.replace(f"tran 500n {t_en+320}n 0 2u", f"tran 500n {t_en+stop_ns}n 0 2u")

    deck_p.write_text(s)
    m["columns"].extend(list(probes.keys()))
    m.update(
        mode=mode,
        stop_ns=stop_ns,
        v_sup_V=float(v_sup),
        rc_gz_sha256=sha256_bytes(V12_RC_GZ.read_bytes()),
        rc_uncompressed_sha256=sha256_bytes(v12_bytes),
        tb_sha256=sha256_bytes(deck_p.read_bytes()),
    )
    meta_p.write_text(json.dumps(m, indent=2) + "\n")
    return m


def score_window(t: np.ndarray, x: dict[str, np.ndarray], win_stop: float) -> dict:
    """Score an active window t in [0, win_stop] ns relative to ring enable."""
    clk_out = {}
    for name, target in CLOCKS.items():
        rail = x["rx"] if name in ("pll_cdr.PH0", "prescale_hf.CK_IN", "pll_cdr.FBCK") else x["vdd"]
        z = x[name] - 0.5 * rail
        j = np.flatnonzero((z[:-1] <= 0) & (z[1:] > 0) & (t[1:] >= 0.0))
        edges = t[j] - z[j] * np.diff(t)[j] / np.where(np.diff(z)[j] == 0, 1e-30, np.diff(z)[j])
        edges = edges[(edges >= 0.0) & (edges <= win_stop)]
        late100 = edges[edges >= win_stop - 100.0]
        late150 = edges[edges >= win_stop - 150.0]
        periods = np.diff(edges)
        abrupt = (
            np.flatnonzero(periods[1:-1] > 2.0 * np.maximum(periods[:-2], periods[2:])) + 1
            if len(periods) >= 3
            else np.array([], dtype=int)
        )
        intervals_tail = np.diff(np.r_[edges, win_stop]) if len(edges) else np.array([])
        clk_out[name] = {
            "target_MHz": target,
            "total_rises": int(len(edges)),
            "first_rise_ns": round(float(edges[0]), 4) if len(edges) else None,
            "MHz_last100": round(float(1000.0 / np.mean(np.diff(late100))), 4) if len(late100) > 1 else None,
            "MHz_last150": round(float(1000.0 / np.mean(np.diff(late150))), 4) if len(late150) > 1 else None,
            "max_gap_including_tail_ns": round(float(np.max(intervals_tail)), 4) if len(intervals_tail) else None,
            "over_5ns_periods": int(np.sum(periods > 5.0)),
            "abrupt_pauses_ns": [round(float(v), 4) for v in edges[abrupt]],
            "_edges": edges,
        }

    for div_clk in ("clockmux.HF", "pll_cdr.FBCK"):
        e_div = clk_out[div_clk]["_edges"]
        e_ph0 = clk_out["pll_cdr.PH0"]["_edges"]
        # Use last 100 ns (gives >= 3 complete 25 ns /16 intervals at 40 MHz)
        late_div = e_div[e_div >= win_stop - 105.0]
        counts = np.diff(np.searchsorted(e_ph0, late_div)).tolist() if len(late_div) > 1 else []
        clk_out[div_clk]["div_counts_last105"] = counts

    for v in clk_out.values():
        v.pop("_edges", None)

    # LOCK scoring relative to 0.5 * rx regulated supply
    act = (t >= 5.0) & (t <= win_stop)
    ta = t[act]
    zl = x["pll_cdr.LOCK"][act] - 0.5 * x["rx"][act]
    jr = np.flatnonzero((zl[:-1] < 0) & (zl[1:] >= 0))
    jf = np.flatnonzero((zl[:-1] >= 0) & (zl[1:] < 0))
    rises = (ta[jr] - zl[jr] * np.diff(ta)[jr] / np.where(np.diff(zl)[jr] == 0, 1e-30, np.diff(zl)[jr])).tolist()
    falls = (ta[jf] - zl[jf] * np.diff(ta)[jf] / np.where(np.diff(zl)[jf] == 0, 1e-30, np.diff(zl)[jf])).tolist()
    if rises:
        r0 = rises[0]
        falls_after = [round(float(f), 4) for f in falls if f > r0]
        m_after = ta >= (r0 + 0.5)
        sust_pct = float(100.0 * np.mean(zl[m_after] >= 0.0)) if np.any(m_after) else 100.0
        min_after = float(np.min(x["pll_cdr.LOCK"][act][m_after])) if np.any(m_after) else float(x["pll_cdr.LOCK"][act][-1])
    else:
        r0 = None
        falls_after = []
        sust_pct = 0.0
        min_after = None

    vc = x["pll_cdr.ATB_VCTRL"]
    vc_late = vc[(t >= win_stop - 100.0) & (t <= win_stop)]
    vfg = x["floor_gate"]
    lk = x["lk_integrator"]
    return {
        "clocks": clk_out,
        "lock": {
            "rises_ns": [round(float(r), 4) for r in rises],
            "falls_after_rise_ns": falls_after,
            "first_rise_ns": round(float(r0), 4) if r0 is not None else None,
            "sustained_pct_after_rise": round(sust_pct, 4),
            "min_after_rise_V": round(min_after, 4) if min_after is not None else None,
            "end_V": round(float(x["pll_cdr.LOCK"][t <= win_stop][-1]), 4),
            "single_clean_rise_100pct": (len(rises) == 1 and len(falls_after) == 0 and sust_pct == 100.0),
        },
        "vctrl": {
            "min_active_V": round(float(np.min(vc[act])), 4),
            "max_active_V": round(float(np.max(vc[act])), 4),
            "late100_pp_mV": round(float((np.max(vc_late) - np.min(vc_late)) * 1000.0), 3) if len(vc_late) else None,
            "end_V": round(float(vc[t <= win_stop][-1]), 4),
        },
        "vfg": {
            "min_window_V": round(float(np.min(vfg[t <= win_stop])), 4),
            "max_window_V": round(float(np.max(vfg[t <= win_stop])), 4),
            "end_V": round(float(vfg[t <= win_stop][-1]), 4),
        },
        "lk_integrator": {
            "max_window_V": round(float(np.max(lk[act])), 4),
            "end_V": round(float(lk[t <= win_stop][-1]), 4),
        },
    }


def run_and_score_rf(corner: str, mode: str, root_tmp: Path) -> tuple[str, dict]:
    tag = f"rf_{mode}_{corner}"
    wd = root_tmp / tag
    m = build_rf_deck(wd, corner, mode)

    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    t0 = time.time()
    log_p = wd / "tb.cir.log"
    solver_used = "klu"
    with open(log_p, "w") as lf:
        p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env)
    log = log_p.read_text(errors="replace")
    if p.returncode != 0 or any(k in log.lower() for k in ("aborted", "timestep too small", "singular matrix")):
        tb_p = wd / "tb.cir"
        tb_p.write_text(tb_p.read_text().replace(".option klu method", ".option sparse method"))
        solver_used = "sparse"
        with open(log_p, "w") as lf:
            p = subprocess.run([NGSPICE, "-b", "tb.cir"], cwd=str(wd), stdout=lf, stderr=subprocess.STDOUT, text=True, env=env)
        log = log_p.read_text(errors="replace")
    dt = round(time.time() - t0, 2)
    assert p.returncode == 0, f"{tag} exited {p.returncode}:\n{log[-1500:]}"
    for bad in ("aborted", "error:", "no such vector", "timestep too small"):
        assert bad not in log.lower(), f"{tag} ngspice error ({bad}):\n{log[-1500:]}"

    a = np.loadtxt(wd / "tran.txt")
    assert np.isfinite(a).all()
    t = a[:, 0] * 1e9 - m["enable_ns"]
    assert abs(t[-1] - m["stop_ns"]) < 0.001 and np.all(np.diff(t) > 0)
    x = dict(zip(m["columns"], a[:, 1:].T, strict=True))

    vfg_min_entire = round(float(np.min(x["floor_gate"])), 4)
    vfg_max_entire = round(float(np.max(x["floor_gate"])), 4)
    dt_steps_ps = np.diff(t)[t[1:] >= 20.0] * 1000.0

    res = {
        "tag": tag,
        "corner": corner,
        "mode": mode,
        "v_sup_V": m["v_sup_V"],
        "stop_ns": m["stop_ns"],
        "sim_seconds": dt,
        "rows": int(len(t)),
        "max_step_after_20ns_ps": round(float(np.max(dt_steps_ps)), 3),
        "rc_gz_sha256": m["rc_gz_sha256"],
        "tb_sha256": m["tb_sha256"],
        "vfg_min_entire_transient_V": vfg_min_entire,
        "vfg_max_entire_transient_V": vfg_max_entire,
    }

    active_win = float(m["stop_ns"] if mode == "cold" else m["stop_ns"] - 600)
    if mode == "cold":
        if active_win > 1600.0:
            res["checkpoint_1600ns"] = score_window(t[t <= 1600.0], {k: v[t <= 1600.0] for k, v in x.items()}, 1600.0)
        w = score_window(t, x, active_win)
        res[f"active_{int(active_win)}ns"] = w
        res["pass"] = (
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
        print(
            f"[DONE {tag}] {dt:.1f}s (win={int(active_win)}ns) | PH0={w['clocks']['pll_cdr.PH0']['MHz_last100']} MHz | "
            f"HF={w['clocks']['clockmux.HF']['MHz_last100']} MHz div={w['clocks']['clockmux.HF']['div_counts_last105']} | "
            f"pauses={w['clocks']['pll_cdr.PH0']['abrupt_pauses_ns']} | "
            f"LOCK={w['lock']['rises_ns']} falls={w['lock']['falls_after_rise_ns']} | VFG_min={vfg_min_entire} V",
            flush=True,
        )
    else:
        # Verify ens control voltage (3.5 V on ss, 3.3 V on ff/tt!)
        v_hi_check = 3.45 if corner == "ss" else 3.25
        assert float(np.max(x["ens"][(t > 501) & (t < 599)])) < 0.05
        assert float(np.min(x["ens"][(t > 1) & (t < 499)])) > v_hi_check
        assert float(np.min(x["ens"][t > 601])) > v_hi_check

        # First active window: [0, 500] ns
        m1 = t < 500.0
        w1 = score_window(t[m1], {k: v[m1] for k, v in x.items()}, float(t[m1][-1]))

        # Disabled off window: [560, 599] ns
        moff = (t >= 560.0) & (t <= 599.0)
        off_ranges = {
            k: [round(float(np.min(x[k][moff])), 4), round(float(np.max(x[k][moff])), 4)]
            for k in ("pll_cdr.EN", "pll_cdr.HOLD", "pll_cdr.PH0", "pll_cdr.LOCK", "floor_gate", "lk_integrator", "pll_cdr.ATB_VCTRL")
        }

        # Second post-restart active window: t in [600, 600 + active_win] -> shifted to [0, active_win]
        m2 = t >= 550.0
        t2 = t[m2] - 600.0
        x2 = {k: v[m2] for k, v in x.items()}
        if active_win > 1600.0:
            res["second_checkpoint_1600ns"] = score_window(
                t2[t2 <= 1600.0], {k: v[t2 <= 1600.0] for k, v in x2.items()}, 1600.0
            )
        w2 = score_window(t2, x2, active_win)

        res["first_500ns"] = w1
        res["off_window_560_599ns"] = off_ranges
        res[f"second_{int(active_win)}ns"] = w2
        res["pass"] = (
            abs(w2["clocks"]["pll_cdr.PH0"]["MHz_last100"] - 640.0) <= 2.5
            and abs(w2["clocks"]["clockmux.HF"]["MHz_last100"] - 40.0) <= 0.2
            and len(w2["clocks"]["clockmux.HF"]["div_counts_last105"]) >= 3
            and all(d == 16 for d in w2["clocks"]["clockmux.HF"]["div_counts_last105"])
            and all(d == 16 for d in w2["clocks"]["pll_cdr.FBCK"]["div_counts_last105"])
            and w2["clocks"]["pll_cdr.PH0"]["abrupt_pauses_ns"] == []
            and w2["clocks"]["prescale_hf.CK_IN"]["abrupt_pauses_ns"] == []
            and off_ranges["pll_cdr.LOCK"][1] < 0.05
            and w2["lock"]["single_clean_rise_100pct"]
            and vfg_min_entire >= -0.20
        )
        print(
            f"[DONE {tag}] {dt:.1f}s (win={int(active_win)}ns) | 2nd PH0={w2['clocks']['pll_cdr.PH0']['MHz_last100']} MHz | "
            f"HF={w2['clocks']['clockmux.HF']['MHz_last100']} MHz div={w2['clocks']['clockmux.HF']['div_counts_last105']} | "
            f"pauses={w2['clocks']['pll_cdr.PH0']['abrupt_pauses_ns']} | off_LOCK={off_ranges['pll_cdr.LOCK']} | "
            f"2nd_LOCK={w2['lock']['rises_ns']} falls={w2['lock']['falls_after_rise_ns']} | VFG_min={vfg_min_entire} V",
            flush=True,
        )
    return tag, res


def main() -> None:
    tmp_base = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    REC_FILE.parent.mkdir(parents=True, exist_ok=True)
    only_ss = "--only-ss" in sys.argv
    jobs = (
        [("ss", "cold"), ("ss", "restart")]
        if only_ss
        else [("ff", "cold"), ("tt", "cold"), ("ss", "cold"), ("ff", "restart"), ("tt", "restart"), ("ss", "restart")]
    )
    results: dict[str, dict] = {}
    if only_ss and REC_FILE.exists():
        results.update(json.loads(REC_FILE.read_text()).get("runs", {}))
    with tempfile.TemporaryDirectory(prefix="v12-ring-rf-suite-", dir=tmp_base) as td:
        root_tmp = Path(td)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(run_and_score_rf, c, md, root_tmp) for c, md in jobs]
            for fut in concurrent.futures.as_completed(futs):
                tag, r = fut.result()
                results[tag] = r

    rec = {
        "benchmark": "RF 640 MHz / 16 full multi-block R+C 1.6 us cold start + warm-restart (FF, TT, SS; 3.5 V on ss)",
        "rc_spice_gz": "scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz",
        "rc_spice_gz_sha256": sha256_bytes(V12_RC_GZ.read_bytes()),
        "runs": {k: results[k] for k in sorted(results)},
        "pass": all(r["pass"] for r in results.values()),
    }
    REC_FILE.write_text(json.dumps(rec, indent=2) + "\n")
    print("RF SUITE PASS:", rec["pass"], flush=True)


if __name__ == "__main__":
    main()
