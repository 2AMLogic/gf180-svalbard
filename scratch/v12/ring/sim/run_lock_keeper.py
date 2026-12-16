#!/usr/bin/env python3
"""pt_lock2 HOLD keeper (XLKP) evidence for the V12 pt_pll_ring ECO, on the GDS-extracted R+C netlist
scratch/v12/ring/eco/pll_ring_v12.rc.spice.gz (run_rcx.py after build_eco_v12.py):

  1. records/lock_controls.json : the four TT 27 C wired-harness lock-detector controls shared with
     run_wired_suite.py -- (a) cold cycle-slip, (b) cold HOLD = 1, (c) post-lock HOLD hand-over and
     (d) post-lock cycle-slip release (LOCK must still fall once the loop is unlocked after a lock).
  2. records/hold_retention.json: HOLD retention at the 85 C junction-temperature safety corner
     (spec/design-assumptions.md "Junction temperature (safety)"):
       - wired harness `handover_hold1` at 85 C with the keeper, and without it,
       - pt_pll_ring block-level R+C with a 30 us HOLD (TT 27 C, TT 85 C, FF 85 C) with the keeper, and without it.
     The no-keeper runs use scratch/v12/ring/eco/pll_ring_v12_nokeep.rc.spice.gz, the pre-keeper staged
     ECO netlist (sha256 efde47f7...), as negative controls: without the DC path LK droops and LOCK falls.

Every deck is run by `klt sim` as a deck list (multi-unit lists go to the batch fleet,
KLT_SIM_BACKEND=batch, with --wait-for-capacity 600); each unit returns its ngspice streams and
`tran.txt`, which are analysed here with run_wired_suite.py's own metrics.

  python3 scratch/v12/ring/sim/run_lock_keeper.py render    decks + request files into KEEPER_WORKDIR
  python3 scratch/v12/ring/sim/run_lock_keeper.py submit    klt sim --backend batch --submit-only per list
  python3 scratch/v12/ring/sim/run_lock_keeper.py attach    klt sim --attach <job id> per list (wait, collect)
  python3 scratch/v12/ring/sim/run_lock_keeper.py analyze   records from the collected tran.txt
  python3 scratch/v12/ring/sim/run_lock_keeper.py all       render, blocking klt sim run, analyze

Environment: PDK_ROOT (a local gf180mcuD install), NGSPICE_BIN and KLT_BIN are read from the
environment; KEEPER_WORKDIR overrides the run directory (default $TMPDIR/v12-ring-keeper-<netlist sha>).
"""
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_wired_suite as ws  # noqa: E402

REC_DIR = HERE.parent / "records"
KEEP_RC_GZ = ws.V12_RC_GZ
NOKEEP_RC_GZ = ws.ECO_DIR / "pll_ring_v12_nokeep.rc.spice.gz"
KLT = os.environ.get("KLT_BIN", "klt")
CAPACITY_WAIT_S = "600"

LK_PROBE = "xpll.a_1200_91220.n0"
LKB_PROBE = "xpll.a_26312_57536.t1"
HOLDS_PROBE = "xpll.xhf.q.t0"
SCHMITT_VIL_V, SCHMITT_VIH_V = 0.90, 1.83
HOLD_ASSERT_NS = 950
BLOCK_RING_RUN_AFTER_HOLD_NS = 350  # IBIAS -> 0 this long after HOLD: ring and charge pump stop, LK stays frozen
BLOCK_STOP_US = 31  # transient end: ~30 us of static HOLD (REF stops with the ring, so it is cheap to simulate)

# (id, corner, stop_ns, temp_c, mode, netlist) -- the wired harness (run_wired_suite.build_wired_deck)
HARNESS_DECKS = [
    ("ctrl_a_cycleslip_tt27", "tt", 1300, 27, "cycleslip", KEEP_RC_GZ),
    ("ctrl_b_coldhold_tt27", "tt", 1300, 27, "cold_hold1", KEEP_RC_GZ),
    ("ctrl_c_handover_tt27", "tt", 1600, 27, "handover_hold1", KEEP_RC_GZ),
    ("ctrl_d_postlock_cycleslip_tt27", "tt", 1600, 27, "postlock_cycleslip", KEEP_RC_GZ),
    ("hold_c85_keeper_tt", "tt", 1600, 85, "handover_hold1", KEEP_RC_GZ),
    ("hold_c85_nokeep_neg_tt", "tt", 1600, 85, "handover_hold1", NOKEEP_RC_GZ),
]
# (id, corner, temp_c, netlist, hold_assert_ns) -- block-level long HOLD. 950 ns is the hand-over control's edge at
# 27 C (lock at ~800 ns); at 85 C the loop takes until ~983 ns, so the hot decks ask for HOLD at 1300 ns.
BLOCK_DECKS = [
    ("blk_keep_tt27", "tt", 27, KEEP_RC_GZ, 950),
    ("blk_keep_tt85", "tt", 85, KEEP_RC_GZ, 1300),
    ("blk_keep_ff85", "ff", 85, KEEP_RC_GZ, 1300),
    ("blk_nokeep_tt27_neg", "tt", 27, NOKEEP_RC_GZ, 950),
    ("blk_nokeep_tt85_neg", "tt", 85, NOKEEP_RC_GZ, 1300),
]
SECTION = {"tt": "typical", "ff": "ff", "ss": "ss"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def workdir() -> Path:
    tag = hashlib.sha256(KEEP_RC_GZ.read_bytes()).hexdigest()[:12]
    wd = Path(os.environ.get("KEEPER_WORKDIR") or Path(tempfile.gettempdir()) / f"v12-ring-keeper-{tag}")
    return wd


def pdk_expr() -> str:
    """PDK root as the batch runner resolves it ($PDK_ROOT on the executing host)."""
    return "$PDK_ROOT/gf180mcuD"


def portable(text: str) -> str:
    """Rewrite the submitting host's PDK paths to the runner-resolved $PDK_ROOT form."""
    return text.replace(f"{ws.PDK_ROOT}/gf180mcuD", pdk_expr())


def ref_pwl(stop_ns: float) -> str:
    """37.5 MHz reference (26.666667 ns period, 13.133333 ns high) from 5 ns until REF stops."""
    period, high, t0 = 26.666667, 13.133333, 5.0
    pts, t = [], t0
    while t + high < stop_ns:
        pts.append(f"{t:.6f}n 3.3 {t + high:.6f}n 0")
        t += period
    return "PWL(0 0 " + " ".join(pts) + f" {stop_ns:.6f}n 0)"


def build_block_deck(
    wd: Path, rc_gz: Path, corner: str, temp_c: int, stop_us: int = BLOCK_STOP_US, hold_assert_ns: int = 950
) -> dict:
    """pt_pll_ring alone on its R+C netlist: PFD lock, HOLD = 1 at `hold_assert_ns` (latched on the next reference
    falling edge; 350 ns with the ring running, the hand-over of control (c)), then IBIAS = 0 so the ring and the
    charge pump stop and the frozen lock detector is observed for the rest of the transient (static HOLD). The max
    step is LTE-bound (no 20 ps cap), so the quiet HOLD window costs a fraction of the running-ring time."""
    wd.mkdir(parents=True, exist_ok=True)
    ring_stop_ns = hold_assert_ns + BLOCK_RING_RUN_AFTER_HOLD_NS
    ref_stop_ns = ring_stop_ns + 20
    rc_bytes = gzip.decompress(rc_gz.read_bytes())
    (wd / "pt_pll_ring.rc.spice").write_bytes(rc_bytes)
    vecs = [f"v({n})" for n in ("lock", "atb_vctrl", LK_PROBE, LKB_PROBE, HOLDS_PROBE, "ph0", "fbck", "refp")]
    sp = f"""* pt_lock2 HOLD retention: pt_pll_ring block-level R+C ({wd.name})
.include {pdk_expr()}/libs.tech/ngspice/design.ngspice
.lib {pdk_expr()}/libs.tech/ngspice/sm141064.ngspice {SECTION[corner]}
.lib {pdk_expr()}/libs.tech/ngspice/sm141064.ngspice res_typical
.lib {pdk_expr()}/libs.tech/ngspice/sm141064.ngspice diode_typical
.option temp={temp_c} gmin=1e-12 reltol=1e-3
.include pt_pll_ring.rc.spice
VREG vreg 0 2.95
IRB vreg ribias PWL(0 0 10n 0 10.1n 10u {ring_stop_ns}n 10u {ring_stop_ns + 10}n 0)
VREF refs 0 {ref_pwl(ref_stop_ns)}
RREF refs refp 100
CREF refp 0 10f
VEN ens 0 PWL(0 0 10n 0 22n 3.3)
REN ens en 100
CEN en 0 10f
VHOLD holdp 0 PWL(0 0 {hold_assert_ns}n 0 {hold_assert_ns + 1}n 2.95)
* pt_pll_ring 34 ports: REF EN N4 N8 HOLD IBIAS PH0..PH7 LOCK FBCK REFO ATB_VCTRL N5 N10 KP0..KP2 FU0..FU3 FD0..FD3 BAND VDD VSS
XPLL refp en 0 0 holdp ribias ph0 ph1 ph2 ph3 ph4 ph5 ph6 ph7 lock fbck refo atb_vctrl 0 0 0 0 0 0 0 0 0 0 0 0 0 vreg vreg 0 pt_pll_ring
CL0 ph0 0 6e-14
CL1 ph1 0 6e-14
CL2 ph2 0 6e-14
CL3 ph3 0 6e-14
CL4 ph4 0 6e-14
CL5 ph5 0 6e-14
CL6 ph6 0 6e-14
CL7 ph7 0 6e-14
CRO refo 0 20f
CLK lock 0 10f
CFB fbck 0 10f
.option rshunt=1e10
.options klu
.option method=gear maxord=2 reltol=2e-3 vntol=1e-5 abstol=1e-10
.save {' '.join(vecs)}
.tran 20p {stop_us}u 0 5n
.control
run
set wr_singlescale
set numdgt=13
wrdata tran.txt {' '.join(vecs)}
.endc
.end
"""
    (wd / "tb.cir").write_text(sp)
    return {
        "corner": corner,
        "temp_c": temp_c,
        "stop_us": stop_us,
        "hold_assert_ns": hold_assert_ns,
        "ring_stop_ns": ring_stop_ns,
        "ref_stop_ns": ref_stop_ns,
        "rc_source": rc_gz.name,
        "rc_gz_sha256": sha256_bytes(rc_gz.read_bytes()),
        "rc_uncompressed_sha256": sha256_bytes(rc_bytes),
        "tb_sha256": sha256_bytes((wd / "tb.cir").read_bytes()),
    }


def render(wd: Path, vc_664p5: float | None) -> dict:
    """Render every deck under wd/decks/<id> and write the two `klt sim` deck-list requests."""
    decks = wd / "decks"
    meta = {"harness": {}, "block": {}}
    if vc_664p5 is None and os.environ.get("KEEPER_VC"):
        # A recorded calibration (e.g. meta.json of an earlier render) skips the local probe runs.
        vc_664p5 = float(os.environ["KEEPER_VC"])
    if vc_664p5 is None:
        # The control's forcing voltage is calibrated on the keeper netlist itself (5 short single-corner
        # open-loop probes, ~10 s locally), exactly as run_wired_suite.main does.
        vc_664p5 = ws.calibrate_vctrl_for_664p5_tt(decks)
    modes = {
        "cycleslip": f"cycleslip_vctrl_{vc_664p5}",
        "postlock_cycleslip": f"postlock_cycleslip_vctrl_{vc_664p5}",
    }
    for deck_id, corner, stop_ns, temp_c, mode, rc_gz in HARNESS_DECKS:
        d = decks / deck_id
        d.mkdir(parents=True, exist_ok=True)
        _, _, m = ws.build_wired_deck(d, corner=corner, stop_ns=stop_ns, temp_c=temp_c, mode=modes.get(mode, mode), rc_gz=rc_gz)
        tb = d / "tb.cir"
        tb.write_text(portable(tb.read_text()))
        m["vc_force_V"] = vc_664p5 if mode in modes else None
        m["tb_sha256"] = sha256_bytes(tb.read_bytes())
        meta["harness"][deck_id] = m
    for deck_id, corner, temp_c, rc_gz, hold_assert_ns in BLOCK_DECKS:
        meta["block"][deck_id] = build_block_deck(decks / deck_id, rc_gz, corner, temp_c, hold_assert_ns=hold_assert_ns)

    def request(name, ids, workers, timeout_s):
        req = {
            "backend": "batch",
            "models": {"pdk": "gf180mcuD"},
            "batch": {"capacity_wait_s": int(CAPACITY_WAIT_S)},
            "decks": [
                {"id": i, "deck": f"decks/{i}/tb.cir", "outputs": ["tran.txt"], "timeout_s": timeout_s} for i in ids
            ],
            "options": {"max_workers": workers, "timeout_s": timeout_s},
        }
        (wd / f"{name}.request.json").write_text(json.dumps(req, indent=2) + "\n")
        return req

    request("harness", [d[0] for d in HARNESS_DECKS], len(HARNESS_DECKS), 7200)
    request("block", [d[0] for d in BLOCK_DECKS], len(BLOCK_DECKS), 7200)
    (wd / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def klt(args: list[str], log: Path) -> dict:
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    p = subprocess.run([KLT, "sim", *args, "--format", "json"], capture_output=True, text=True, env=env)
    log.write_text(p.stdout + "\n--- stderr ---\n" + p.stderr)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        tail = (p.stdout + p.stderr)[-1500:]
        raise SystemExit(f"klt sim {args[:2]} exited {p.returncode} without a JSON envelope:\n{tail}")


def job_id_of(submit: dict) -> str:
    env = submit.get("environment", {})
    remote = env.get("remote") or submit.get("remote") or {}
    jid = remote.get("job_id") or submit.get("job_id")
    if not jid:
        raise SystemExit(f"submit receipt carries no job id: {json.dumps(submit)[:1500]}")
    return jid


def submit(wd: Path) -> None:
    for name in ("harness", "block"):
        out = klt([str(wd / f"{name}.request.json"), "--backend", "batch", "--submit-only",
                   "--wait-for-capacity", CAPACITY_WAIT_S, "-o", str(wd / "out" / name)], wd / f"{name}.submit.json")
        (wd / f"{name}.job").write_text(job_id_of(out) + "\n")
        print(f"[SUBMIT {name}] job {job_id_of(out)}", flush=True)


def attach(wd: Path) -> None:
    for name in ("harness", "block"):
        jid = (wd / f"{name}.job").read_text().strip()
        out = klt([str(wd / f"{name}.request.json"), "--backend", "batch", "--attach", jid,
                   "-o", str(wd / "out", name), "--report-out", str(wd / f"{name}.report.json")], wd / f"{name}.attach.json")
        print(f"[ATTACH {name}] status {out.get('status')} units {out.get('passed')}/{out.get('unit_count')}", flush=True)


def run_blocking(wd: Path) -> None:
    for name in ("harness", "block"):
        out = klt([str(wd / f"{name}.request.json"), "--backend", "batch", "--wait-for-capacity", CAPACITY_WAIT_S,
                   "-o", str(wd / "out", name), "--report-out", str(wd / f"{name}.report.json")], wd / f"{name}.attach.json")
        print(f"[RUN {name}] status {out.get('status')} units {out.get('passed')}/{out.get('unit_count')}", flush=True)


def unit_dir(wd: Path, name: str, deck_id: str) -> Path:
    return wd / "out" / name / deck_id


def analyze_harness(wd: Path, meta: dict) -> dict:
    results = {}
    for deck_id, _, _, _, mode, _ in HARNESS_DECKS:
        ud = unit_dir(wd, "harness", deck_id)
        tran, stdout = ud / "tran.txt", ud / "stdout.bin"
        assert tran.exists() and stdout.exists(), f"{deck_id}: tran.txt/stdout.bin not collected under {ud}"
        log = stdout.read_bytes().decode(errors="replace")
        (ud / "tb.cir.log").write_text(log)
        wr = next(l for l in (decks_dir(wd) / deck_id / "tb.cir").read_text().splitlines() if l.startswith("wrdata "))
        m = dict(meta["harness"][deck_id])
        m["sim_seconds"] = None
        res = ws.analyze_wired_run(ud, wr.split()[2:], m)
        results[deck_id] = res
        lock = res["lock"]
        print(f"[DONE {deck_id}] PH0={res['clocks']['ph0']['last100_MHz']} MHz | LK end={res['lk_integrator']['end_V']} V | "
              f"LOCK rises={lock['rises_ns']} falls={lock['falls_after_rise_ns']} end={lock['end_V']} V", flush=True)
    return results


def decks_dir(wd: Path) -> Path:
    return wd / "decks"


def analyze_block(wd: Path, meta: dict) -> dict:
    results = {}
    for deck_id, corner, temp_c, _, _ in BLOCK_DECKS:
        ud = unit_dir(wd, "block", deck_id)
        tran, stdout = ud / "tran.txt", ud / "stdout.bin"
        if not tran.exists():
            results[deck_id] = {"meta": meta["block"].get(deck_id, {"corner": corner, "temp_c": temp_c}), "status": "not_run"}
            continue
        assert stdout.exists(), f"{deck_id}: stdout.bin not collected under {ud}"
        log = stdout.read_bytes().decode(errors="replace")
        for bad in ("aborted", "Error:", "no such vector", "timestep too small"):
            assert bad.lower() not in log.lower(), f"ngspice error ({bad}) in {deck_id}:\n{log[-1500:]}"
        a = np.loadtxt(tran)
        t = a[:, 0] * 1e9
        stop_ns = meta["block"][deck_id]["stop_us"] * 1000.0
        assert abs(t[-1] - stop_ns) < 0.01 and np.isfinite(a).all(), f"{deck_id}: tran.txt ends at {t[-1]} ns"
        vlock, vctrl, lk, lkb, holds, ph0 = a[:, 1:7].T
        m = meta["block"][deck_id]
        stop_ring, hold_ns = m["ring_stop_ns"], m["hold_assert_ns"]
        e = ws.crossings(t, ph0, 1.475, "rise")
        pre = e[(e >= hold_ns - 150.0) & (e <= hold_ns - 10.0)]
        run = e[(e >= hold_ns + 50.0) & (e <= stop_ring)]
        w0 = hold_ns + 70.0
        m_run = (t >= w0) & (t <= stop_ring)
        m_h = t >= stop_ring
        rises = ws.crossings(t, vlock, 1.475, "rise")
        falls = ws.crossings(t[t >= w0], vlock[t >= w0], 1.475, "fall")
        m_fit = t >= stop_ring + 200.0
        slope_v_per_ns = float(np.polyfit(t[m_fit], lk[m_fit], 1)[0]) if m_fit.sum() > 2 else float("nan")
        res = {
            "meta": m,
            "rows": int(len(t)),
            "lock_first_rise_ns": round(float(rises[0]), 4) if len(rises) else None,
            "lock_rises": int(len(rises)),
            "pre_hold_window": {
                "from_ns": hold_ns - 150.0,
                "to_ns": hold_ns - 10.0,
                "lock_min_V": round(float(np.min(vlock[(t >= hold_ns - 150.0) & (t <= hold_ns - 10.0)])), 4),
                "lk_min_V": round(float(np.min(lk[(t >= hold_ns - 150.0) & (t <= hold_ns - 10.0)])), 4),
                "lk_max_V": round(float(np.max(lk[(t >= hold_ns - 150.0) & (t <= hold_ns - 10.0)])), 4),
                "ph0_MHz": round(float(1000.0 / np.mean(np.diff(pre))), 4) if len(pre) > 1 else None,
                "atb_vctrl_end_V": round(float(np.interp(940.0, t, vctrl)), 4),
            },
            "ring_running_hold_window": {
                "from_ns": round(w0, 1),
                "to_ns": stop_ring,
                "holds_min_V": round(float(np.min(holds[m_run])), 4),
                "ph0_MHz": round(float(1000.0 / np.mean(np.diff(run))), 4) if len(run) > 1 else None,
                "lk_min_V": round(float(np.min(lk[m_run])), 4),
                "lk_max_V": round(float(np.max(lk[m_run])), 4),
                "lk_end_V": round(float(np.interp(stop_ring, t, lk)), 4),
                "lock_sustained_pct": round(float(100.0 * np.mean(vlock[m_run] >= 1.475)), 4),
            },
            "static_hold_window": {
                "from_ns": stop_ring,
                "to_ns": stop_ns,
                "duration_us": round((stop_ns - stop_ring) / 1000.0, 3),
                "holds_min_V": round(float(np.min(holds[m_h])), 4),
                "lk_start_V": round(float(np.interp(stop_ring, t, lk)), 4),
                "lk_min_V": round(float(np.min(lk[m_h])), 4),
                "lk_max_V": round(float(np.max(lk[m_h])), 4),
                "lk_end_V": round(float(lk[-1]), 4),
                "lkb_max_V": round(float(np.max(lkb[m_h])), 4),
                "lk_droop_mV_per_us": round(float(-slope_v_per_ns * 1e6), 3),
                "lock_min_V": round(float(np.min(vlock[m_h])), 4),
                "lock_sustained_pct": round(float(100.0 * np.mean(vlock[m_h] >= 1.475)), 4),
            },
            "lock_falls_after_hold_ns": [round(float(v), 4) for v in falls],
        }
        results[deck_id] = res
        print(f"[DONE {deck_id}] rise={res['lock_first_rise_ns']} ns | static HOLD {res['static_hold_window']['duration_us']} us: "
              f"LK {res['static_hold_window']['lk_start_V']} -> {res['static_hold_window']['lk_end_V']} V "
              f"({res['static_hold_window']['lk_droop_mV_per_us']} mV/us) | LOCK falls={res['lock_falls_after_hold_ns']}",
              flush=True)
    return results


def handover_metrics(res: dict) -> dict:
    w = res["handover_window_960_1600ns"]
    lk = res["lk_integrator"]
    return {
        "rc_spice_gz_sha256": res["meta"]["rc_gz_sha256"],
        "temp_c": res["meta"]["temp_c"],
        "tb_sha256": res["meta"]["tb_sha256"],
        "lock_first_rise_ns": res["lock"]["first_rise_ns"],
        "lock_falls_ns": w["lock_falls_ns"],
        "lock_sustained_pct": w["lock_sustained_pct"],
        "lock_min_V": w["lock_min_V"],
        "holds_min_V": w["holds_min_V"],
        "lk_min_V": w["lk_min_V"],
        "lk_max_after_22ns_V": lk["max_after_22ns_V"],
        "lk_end_V": w["lk_end_V"],
        "lk_droop_mV": round(float((lk["max_after_22ns_V"] - w["lk_min_V"]) * 1000.0), 3),
        "retained": bool(w["lock_sustained_pct"] == 100.0 and w["lock_falls_ns"] == [] and w["lk_min_V"] >= SCHMITT_VIH_V),
        "sim_seconds": res.get("sim_seconds"),
    }


def retained_block(res: dict) -> bool:
    """LOCK rose before HOLD was requested and is still high, with LK above V_IH, through both HOLD windows."""
    h = res["static_hold_window"]
    rise = res["lock_first_rise_ns"]
    return bool(
        res["lock_rises"] == 1
        and rise is not None
        and rise < res["meta"]["hold_assert_ns"]
        and res["ring_running_hold_window"]["lock_sustained_pct"] == 100.0
        and res["lock_falls_after_hold_ns"] == []
        and h["lock_sustained_pct"] == 100.0
        and h["lk_min_V"] >= SCHMITT_VIH_V
    )


def analyze(wd: Path, with_harness: bool = True) -> dict:
    meta = json.loads((wd / "meta.json").read_text())
    h = None
    if with_harness:
        h = analyze_harness(wd, meta)
    b = analyze_block(wd, meta)

    if h is not None:
        # Record 1: the four lock-detector controls on the keeper netlist (TT 27 C)
        tags = {
            "ctrl_cycleslip_664p5_tt": h["ctrl_a_cycleslip_tt27"],
            "ctrl_cold_hold1_tt": h["ctrl_b_coldhold_tt27"],
            "ctrl_postlock_hold1_tt": h["ctrl_c_handover_tt27"],
            "ctrl_postlock_cycleslip_tt": h["ctrl_d_postlock_cycleslip_tt27"],
        }
        rec_ctrl = ws.lock_control_record(
            tags, "Four Lock-Detector Controls on GDS-extracted pll_ring_v12.rc.spice.gz with the pt_lock2 XLKP keeper (TT 27 C)"
        )
        (REC_DIR / "lock_controls.json").write_text(json.dumps(rec_ctrl, indent=2) + "\n")

    # Record 2: HOLD retention with negative controls on the pre-keeper netlist
    ran = lambda r: r.get("status") != "not_run"  # noqa: E731
    keep_ids = ("blk_keep_tt27", "blk_keep_tt85", "blk_keep_ff85")

    def neg_control(neg: dict) -> dict:
        """The pre-keeper netlist on the same decks: a discriminating control loses LK (and ideally LOCK) where the
        keeper decks hold it."""
        if not ran(neg):
            return {"status": "not_run", "discriminates": False}
        w = neg["static_hold_window"]
        drop = round(float(w["lk_start_V"] - w["lk_min_V"]), 4)
        return {
            "lock_falls_after_hold_ns": neg["lock_falls_after_hold_ns"],
            "lk_droop_mV_per_us": w["lk_droop_mV_per_us"],
            "lk_drop_V": drop,
            "lk_min_V": w["lk_min_V"],
            "discriminates": bool(len(neg["lock_falls_after_hold_ns"]) >= 1 or drop >= 0.5),
        }

    neg85 = neg_control(b["blk_nokeep_tt85_neg"])
    neg27 = neg_control(b["blk_nokeep_tt27_neg"])
    keeper_retained = {k: (retained_block(b[k]) if ran(b[k]) else None) for k in keep_ids}
    rec_hold = {
        "benchmark": "pt_lock2 HOLD retention with the LKB keeper (XLKP): post-lock HOLD = 1 on GDS-extracted R+C netlists",
        "keeper": "XLKP LK LKB VDD VDD pfet_03v3 w=0.42u l=4u (analog/timing/pll_ring.spice, pt_lock2)",
        "block_deck": (
            "pt_pll_ring R+C: PFD lock, HOLD = 1 at hold_assert_ns (latched on the next reference falling edge), ring and "
            "charge pump stopped by IBIAS = 0 at ring_stop_ns and REF 20 ns later, then the frozen lock detector observed "
            "to stop_us; max step 5 ns (LTE-bound while the ring runs); per-deck times in meta"
        ),
        "schmitt_thresholds_V": {"V_IL": SCHMITT_VIL_V, "V_IH": SCHMITT_VIH_V},
        "netlists": {
            "keeper": {"file": KEEP_RC_GZ.name, "sha256": sha256_bytes(KEEP_RC_GZ.read_bytes())},
            "nokeeper_negative_control": {"file": NOKEEP_RC_GZ.name, "sha256": sha256_bytes(NOKEEP_RC_GZ.read_bytes())},
        },
        "block_level": b,
        "negative_controls": {"tt85": neg85, "tt27": neg27},
        "wired_harness_handover_85c": (
            {
                "keeper_tt": handover_metrics(h["hold_c85_keeper_tt"]),
                "nokeeper_tt_negative_control": handover_metrics(h["hold_c85_nokeep_neg_tt"]),
            }
            if h is not None
            else {"status": "not_run", "decks": ["hold_c85_keeper_tt", "hold_c85_nokeep_neg_tt"]}
        ),
        "block_level_pass": bool(
            keeper_retained["blk_keep_tt27"] and keeper_retained["blk_keep_tt85"] and neg85["discriminates"]
        ),
        "keeper_decks_retained": keeper_retained,
        "wired_harness_lock_controls": (
            {"status": "pass" if rec_ctrl["pass"] else "fail", "record": "lock_controls.json"} if h is not None
            else {"status": "not_run", "record": "lock_controls.json"}
        ),
    }
    rec_hold["pass"] = rec_hold["block_level_pass"] and h is not None and all(
        handover_metrics(r)["retained"] for r in (h["hold_c85_keeper_tt"],)
    ) and handover_metrics(h["hold_c85_nokeep_neg_tt"])["lk_droop_mV"] > 10.0 * max(
        handover_metrics(h["hold_c85_keeper_tt"])["lk_droop_mV"], 0.0
    )
    (REC_DIR / "hold_retention.json").write_text(json.dumps(rec_hold, indent=2) + "\n")
    print("LOCK CONTROLS pass:", None if h is None else rec_ctrl["pass"], "| HOLD RETENTION block pass:",
          rec_hold["block_level_pass"], "| overall pass:", rec_hold["pass"], flush=True)
    return rec_hold


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    wd = workdir()
    REC_DIR.mkdir(parents=True, exist_ok=True)
    if cmd == "render":
        render(wd, None)
    elif cmd == "submit":
        submit(wd)
    elif cmd == "attach":
        attach(wd)
    elif cmd == "analyze":
        analyze(wd)
    elif cmd == "analyze-block":
        analyze(wd, with_harness=False)
    elif cmd == "all":
        render(wd, None)
        run_blocking(wd)
        analyze(wd)
    else:
        raise SystemExit(f"unknown command {cmd!r}: render | submit | attach | analyze | analyze-block | all")
    print("workdir:", wd)


if __name__ == "__main__":
    main()
