#!/usr/bin/env python3
"""Full-chip GDS connectivity, K1 full-binding top LVS, K2 supply/island isolation, and K2 hook IR verifier for V14.

Runs natively via KLayout + Python (`OMP_NUM_THREADS=1`, `threads<=2`) on `<v14_run_dir>/chip/pt_chip_top.gds`:
  1. K1 (`k1_extract.py` against regenerated `KH_CONN=1` SPICE netlist from `chip.conn` + `lvs_decap.py`
     and `pt_digital_macro.lef`):
     - `seed_defect=none` -> `PASS` (`0` P0 findings, `0` opens, `0` shorts, `100%` binding)
     - Negative controls `disconnect_c_pin`, `unbind_provider_pad`, `non_bond_single_pin` -> all caught (`FAIL`)
  2. K2 Supply & Island Isolation (`k2_supply.py`):
     - `real` -> `PASS` (`0` PAD/CONT/ISLAND/SHORT fails)
     - Negative controls `NEG=break` and `NEG=short` -> both caught (`FAIL`)
  3. K2 Hook Joint & Heavy Pin IR (`k2_hookir.py`):
     - `real` -> `PASS` (`0` OVER / NO JOINT fails), written to `--k2-ir-out` for `audit_dc_em.py`
     - Negative control `NEG=onecut` -> caught (`FAIL`)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
PROJ = REPO_ROOT / "projects/programmable_transceiver_platform"
KILLERS = PROJ / "integration/killers"
DEFAULT_KLAYOUT = Path("/Users/rwalters/.local/bin/klayout")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_spice_subckt_pins(path: Path, subckt: str) -> list[str] | None:
    lines: list[str] = []
    for ln in path.read_text().splitlines():
        if ln.startswith("+") and lines:
            lines[-1] += " " + ln[1:]
        else:
            lines.append(ln)
    for ln in lines:
        s = ln.split("$")[0].strip()
        if not s or s[0] == "*":
            continue
        t = s.split()
        if t[0].lower() == ".subckt" and t[1] == subckt:
            return [p for p in t[2:] if "=" not in p]
    return None


def check_digital_lef_vs_ref(lef_path: Path, ref_path: Path) -> dict[str, Any]:
    lef = lef_path.read_text()
    ref_pins = set(parse_spice_subckt_pins(ref_path, "pt_digital_macro") or [])
    lef_sig: dict[str, str] = {}
    lef_pg: set[str] = set()
    for name, body in re.findall(r"\n\s*PIN (\S+)(.*?)\n\s*END \1", lef, re.S):
        if re.search(r"USE (POWER|GROUND)", body):
            lef_pg.add(name)
        else:
            d = "INPUT" if "DIRECTION INPUT" in body else ("OUTPUT" if "DIRECTION OUTPUT" in body else "INOUT")
            lef_sig[name] = d
    missing_in_ref = sorted(set(lef_sig) - ref_pins)
    extra_in_ref = sorted(ref_pins - set(lef_sig))
    return {
        "lef_signal_pins": len(lef_sig),
        "lef_pg_pins": sorted(lef_pg),
        "ref_signal_pins": len(ref_pins),
        "lef_c_pins": sum(1 for p in lef_sig if p.startswith("c_")),
        "lef_s_pins": sum(1 for p in lef_sig if p.startswith("s_")),
        "missing_in_ref": missing_in_ref,
        "extra_in_ref": extra_in_ref,
        "ok": (not missing_in_ref and not extra_in_ref and {"VDD", "VSS"} <= lef_pg),
    }


def run_k1_native(
    chip: str,
    run_dir: Path,
    klayout_bin: Path,
    seed_defect: str,
    threads: int,
    regen_ref: Path,
    ports_path: Path,
    ref_matches_run: bool | None,
    lef_check: dict[str, Any],
    work_root: Path,
) -> dict[str, Any]:
    t0 = time.time()
    out_dir = work_root / f"k1_{chip}_{seed_defect}"
    out_dir.mkdir(parents=True, exist_ok=True)
    gds_path = run_dir / "chip/pt_chip_top.gds"
    man_path = run_dir / "chip/manifest.json"
    env = dict(os.environ, OMP_NUM_THREADS="1")
    cmd = [
        str(klayout_bin),
        "-b",
        "-zz",
        "-r",
        str(KILLERS / "k1_extract.py"),
        "-rd",
        f"gds={gds_path}",
        "-rd",
        f"ref={regen_ref}",
        "-rd",
        f"manifest={man_path}",
        "-rd",
        f"ports={ports_path}",
        "-rd",
        f"chip={chip}",
        "-rd",
        f"out={out_dir}",
        "-rd",
        f"threads={threads}",
        "-rd",
        f"seed_defect={seed_defect}",
        "-rd",
        "dump_conn=0",
    ]
    proc = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    res_path = out_dir / "k1_extract.json"
    if proc.returncode not in (0, 1) or not res_path.is_file():
        raise RuntimeError(f"k1_extract.py failed (seed={seed_defect}, rc={proc.returncode}):\n{proc.stdout[-3000:]}")
    res = json.loads(res_path.read_text())
    res["ref_matches_run_ref_spice"] = ref_matches_run
    res["digital_lef_check"] = lef_check
    if ref_matches_run is False:
        res["p0_findings"].append({"kind": "ref_spice_mismatch_vs_chip_conn"})
    if not lef_check["ok"]:
        res["p0_findings"].append({"kind": "digital_lef_ref_mismatch", "detail": lef_check})
    res["counts"]["p0_findings"] = len(res["p0_findings"])
    res["pass_"] = len(res["p0_findings"]) == 0
    res["elapsed_wall_s"] = round(time.time() - t0, 2)
    return res


def run_k2_supply_one(chip: str, run_dir: Path, out_path: Path, neg: str = "") -> dict[str, Any]:
    t0 = time.time()
    env = dict(os.environ, OMP_NUM_THREADS="1", NEG=neg)
    cmd = [sys.executable, str(KILLERS / "k2_supply.py"), chip, str(run_dir), str(out_path)]
    proc = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode not in (0, 1) or not out_path.is_file():
        raise RuntimeError(f"k2_supply.py failed (NEG={neg!r}, rc={proc.returncode}):\n{proc.stdout[-3000:]}")
    doc = json.loads(out_path.read_text())
    doc["elapsed_s"] = round(time.time() - t0, 2)
    return doc


def run_k2_hookir_one(chip: str, run_dir: Path, out_path: Path, neg: str = "") -> dict[str, Any]:
    t0 = time.time()
    env = dict(os.environ, OMP_NUM_THREADS="1", NEG=neg)
    heavy_path = run_dir / "heavy.json"
    cmd = [sys.executable, str(KILLERS / "k2_hookir.py"), chip, str(run_dir), str(heavy_path), str(out_path)]
    proc = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode not in (0, 1) or not out_path.is_file():
        raise RuntimeError(f"k2_hookir.py failed (NEG={neg!r}, rc={proc.returncode}):\n{proc.stdout[-3000:]}")
    doc = json.loads(out_path.read_text())
    doc["elapsed_s"] = round(time.time() - t0, 2)
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--chip", required=True, choices=["rf", "wired"])
    ap.add_argument("--run-dir", required=True, type=Path)
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--k2-ir-out", required=True, type=Path, help="Output path for full k2_<chip>_v14_ir.json")
    ap.add_argument("--klayout-bin", type=Path, default=DEFAULT_KLAYOUT)
    ap.add_argument("--threads", type=int, default=2)
    args = ap.parse_args(argv)

    if args.threads < 1 or args.threads > 2:
        raise SystemExit("ERROR: --threads must be 1 or 2")

    t_all = time.time()
    run_dir = args.run_dir.resolve()
    gds_path = run_dir / "chip/pt_chip_top.gds"
    man_path = run_dir / "chip/manifest.json"
    lef_path = run_dir / "lef/pt_digital_macro.lef"
    run_ref_path = run_dir / "lvs/pt_chip_top.ref.spice"
    gds_sha = sha256_file(gds_path)

    fails: list[str] = []

    with tempfile.TemporaryDirectory(prefix=f"v14_conn_{args.chip}_") as td:
        work = Path(td)
        regen_ref = work / "regen.ref.spice"
        env_kh = dict(os.environ, KH_CONN="1", OMP_NUM_THREADS="1")
        subprocess.run(
            [sys.executable, str(PROJ / "integration/signoff/lvs/gen_netlist.py"), str(regen_ref), "--chip", args.chip],
            env=env_kh,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [sys.executable, str(PROJ / "integration/assembly/lvs_decap.py"), str(regen_ref), str(man_path)],
            env=env_kh,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        ref_matches_run = (regen_ref.read_text() == run_ref_path.read_text()) if run_ref_path.is_file() else None
        lef_check = check_digital_lef_vs_ref(lef_path, regen_ref)

        sys.path.insert(0, str(PROJ / "integration/chips"))
        import check_top as ct  # type: ignore

        _inst, ports, _w, err = ct.parse(ct.read_conn(str(PROJ / f"integration/chips/{args.chip}/chip.conn")))
        if err:
            raise RuntimeError(f"chip.conn parse error: {err}")
        ports_path = work / "ports.json"
        ports_path.write_text(json.dumps(sorted(ports)))

        # 1. K1 real + 3 negative controls
        k1_real = run_k1_native(
            args.chip, run_dir, args.klayout_bin, "none", args.threads, regen_ref, ports_path, ref_matches_run, lef_check, work
        )
        if not k1_real["pass_"]:
            fails.append(f"K1 real failed with {len(k1_real['p0_findings'])} P0 findings")
        print(f"[K1 {args.chip}-v14 real] pass={k1_real['pass_']} p0={len(k1_real['p0_findings'])} ({k1_real['elapsed_wall_s']}s)", flush=True)

        k1_negctls: dict[str, Any] = {}
        for seed in ("disconnect_c_pin", "unbind_provider_pad", "non_bond_single_pin"):
            nr = run_k1_native(
                args.chip, run_dir, args.klayout_bin, seed, args.threads, regen_ref, ports_path, ref_matches_run, lef_check, work
            )
            caught = (not nr["pass_"]) and len(nr["p0_findings"]) > 0
            k1_negctls[seed] = {
                "expected": "FAIL",
                "observed_pass": nr["pass_"],
                "p0_findings_count": len(nr["p0_findings"]),
                "p0_findings_sample": nr["p0_findings"][:5],
                "caught": caught,
                "elapsed_s": nr["elapsed_wall_s"],
            }
            if not caught:
                fails.append(f"K1 negative control {seed} was NOT caught!")
            print(f"[K1 {args.chip}-v14 negctl={seed}] caught={caught} p0={len(nr['p0_findings'])} ({nr['elapsed_wall_s']}s)", flush=True)

        # 2. K2 Supply real + 2 negative controls
        k2_sup_real = run_k2_supply_one(args.chip, run_dir, work / "k2_supply_real.json", neg="")
        if k2_sup_real["result"] != "PASS" or len(k2_sup_real["fails"]) != 0:
            fails.append(f"K2 supply real failed: {k2_sup_real['fails'][:10]}")
        print(f"[K2 supply {args.chip}-v14 real] {k2_sup_real['result']} fails={len(k2_sup_real['fails'])} ({k2_sup_real['elapsed_s']}s)", flush=True)

        k2_sup_negctls: dict[str, Any] = {}
        for neg in ("break", "short"):
            ns = run_k2_supply_one(args.chip, run_dir, work / f"k2_supply_{neg}.json", neg=neg)
            caught = ns["result"] == "FAIL" and len(ns["fails"]) > 0
            k2_sup_negctls[neg] = {
                "expected": "FAIL",
                "observed_result": ns["result"],
                "fails_count": len(ns["fails"]),
                "fails_sample": ns["fails"][:5],
                "seed": ns.get("seed"),
                "caught": caught,
                "elapsed_s": ns["elapsed_s"],
            }
            if not caught:
                fails.append(f"K2 supply negative control NEG={neg} was NOT caught!")
            print(f"[K2 supply {args.chip}-v14 NEG={neg}] caught={caught} fails={len(ns['fails'])} ({ns['elapsed_s']}s)", flush=True)

        # 3. K2 Hook IR real + NEG=onecut
        args.k2_ir_out.parent.mkdir(parents=True, exist_ok=True)
        k2_ir_real = run_k2_hookir_one(args.chip, run_dir, args.k2_ir_out, neg="")
        if k2_ir_real["result"] != "PASS" or len(k2_ir_real["fails"]) != 0:
            fails.append(f"K2 hookir real failed: {k2_ir_real['fails'][:10]}")
        print(f"[K2 hookir {args.chip}-v14 real] {k2_ir_real['result']} fails={len(k2_ir_real['fails'])} ({k2_ir_real['elapsed_s']}s)", flush=True)

        k2_ir_neg = run_k2_hookir_one(args.chip, run_dir, work / "k2_hookir_onecut.json", neg="onecut")
        ir_neg_caught = k2_ir_neg["result"] == "FAIL" and len(k2_ir_neg["fails"]) > 0
        if not ir_neg_caught:
            fails.append("K2 hookir negative control NEG=onecut was NOT caught!")
        print(f"[K2 hookir {args.chip}-v14 NEG=onecut] caught={ir_neg_caught} fails={len(k2_ir_neg['fails'])} ({k2_ir_neg['elapsed_s']}s)", flush=True)

    # Highlight V14 target pins in K2 hookir summary if RF
    target_hook_rows = [
        r for r in k2_ir_real["rows"]
        if r.get("pin") in ("rxmix_i.VSS", "rxmix_q.VSS", "bbfilter_i.VSS", "bbfilter_q.VSS", "isw_rf_rx.VDD", "isw_rf_tx.VDD", "isw_rf_tx_b.VDD", "isw_wired_tx_a.VDD", "isw_wired_tx_b.VDD")
    ]

    out_doc = {
        "tool": "verify_v14_connectivity_lvs.py",
        "chip": f"pt_{args.chip}-v14",
        "gds": str(gds_path),
        "gds_sha256": gds_sha,
        "result": "PASS" if len(fails) == 0 else "FAIL",
        "fails": fails,
        "k1_full_binding_top_lvs": {
            "result": "PASS" if k1_real["pass_"] else "FAIL",
            "counts": k1_real["counts"],
            "p0_findings": k1_real["p0_findings"],
            "ref_matches_run_ref_spice": k1_real["ref_matches_run_ref_spice"],
            "digital_lef_check": k1_real["digital_lef_check"],
            "known_errata_observed": k1_real.get("known_errata_observed", []),
            "negative_controls": k1_negctls,
            "elapsed_s": k1_real["elapsed_wall_s"],
        },
        "k2_supply_and_island_isolation": {
            "result": k2_sup_real["result"],
            "counts": k2_sup_real["counts"],
            "fails": k2_sup_real["fails"],
            "warn_count": len(k2_sup_real.get("warn", [])),
            "island_switches": k2_sup_real.get("island_switches", {}),
            "negative_controls": k2_sup_negctls,
            "elapsed_s": k2_sup_real["elapsed_s"],
        },
        "k2_hook_joint_ir": {
            "result": k2_ir_real["result"],
            "pins_audited": k2_ir_real["pins"],
            "fails": k2_ir_real["fails"],
            "k2_ir_json": str(args.k2_ir_out),
            "k2_ir_sha256": sha256_file(args.k2_ir_out),
            "target_supply_pins_summary": target_hook_rows,
            "negative_control_onecut": {
                "expected": "FAIL",
                "observed_result": k2_ir_neg["result"],
                "fails_count": len(k2_ir_neg["fails"]),
                "fails_sample": k2_ir_neg["fails"][:5],
                "caught": ir_neg_caught,
                "elapsed_s": k2_ir_neg["elapsed_s"],
            },
            "elapsed_s": k2_ir_real["elapsed_s"],
        },
        "elapsed_s": round(time.time() - t_all, 2),
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out_doc, indent=2) + "\n")
    print(
        f"Full-chip Connectivity & LVS ({out_doc['chip']}): {out_doc['result']} "
        f"(K1+3neg, K2_supply+2neg, K2_hookir+1neg) in {out_doc['elapsed_s']}s",
        flush=True,
    )
    return 0 if len(fails) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
