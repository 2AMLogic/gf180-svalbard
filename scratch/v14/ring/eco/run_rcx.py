#!/usr/bin/env python3
"""Full Magic 8.3.678 R+C Extraction (V11/V12 diag recipe, MANDATE 4a fixcap) for pll_ring_v14.gds:
- Runs Magic 8.3.678 flattened C-only + full extresist (threshold 0, mindelay 0, minresist 0,
  ignore VSUBS, simplify off) + rcext.fixcap repair.
- Enforces exact 34-port order match against analog/timing/generated/pll_ring.ext.spice.
- Verifies zero sub-milliohm stiff resistors (min_r_ohm >= 0.001 ohm, sub_milliohm_resistors == 0).
- Writes deterministic scratch/v14/ring/eco/pll_ring_v14.rc.spice.gz (mtime=0).
- Resolves internal extracted root & probe node names (VFG, VFP, LK, LKB, LKQ, LKQB, LPEN, ENB, PEN,
  PENB, HOLDS, DN, UP) by unique transistor topology and audits TIM-39 coupling against V11.
- Writes scratch/v14/ring/records/rcx.json.
"""
import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CONV = ROOT / "projects/programmable_transceiver_platform/analog/converters"
sys.path.insert(0, str(CONV))
sys.path.insert(0, str(CONV / "lib"))
from rcext import base, fixcap, joined, netstats, val  # noqa: E402

GDS = HERE / "pll_ring_v14.gds"
REF_EXT = ROOT / "projects/programmable_transceiver_platform/analog/timing/generated/pll_ring.ext.spice"
V11_CONLY = ROOT / "scratch/v11/ring/rcx-vf/rcx/pt_pll_ring.conly.spice"
OUT_RC_GZ = HERE / "pll_ring_v14.rc.spice.gz"
REC = HERE.parent / "records/rcx.json"
PDK_ROOT = Path(os.environ.get("PDK_ROOT", "/Users/rwalters/pdks/pdk-root"))
MAGIC_RC = PDK_ROOT / "gf180mcuD/libs.tech/magic/gf180mcuD.magicrc"


def find_magic() -> str:
    if os.environ.get("MAGIC_BIN") and os.path.exists(os.environ["MAGIC_BIN"]):
        return os.environ["MAGIC_BIN"]
    tmp = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    cands = sorted(glob.glob(f"{tmp}/v12-ring-*/magic/bin/magic"))
    if cands:
        return cands[-1]
    return shutil.which("magic") or "magic"


def parse_fets(spice_txt: str) -> list[dict]:
    fets = []
    for line in joined(spice_txt):
        s = line.strip()
        if not s.startswith("X"):
            continue
        tok = s.split()
        if len(tok) < 6:
            continue
        model = next((t for t in tok[5:] if t in ("nfet_03v3", "pfet_03v3")), None)
        if not model:
            continue
        params = dict(t.split("=", 1) for t in tok[5:] if "=" in t)
        w = round(val(params.get("w", "0")) * 1e6, 3)
        l = round(val(params.get("l", "0")) * 1e6, 3)
        fets.append(
            {
                "inst": tok[0],
                "d": tok[1],
                "g": tok[2],
                "s": tok[3],
                "b": tok[4],
                "db": base(tok[1]),
                "gb": base(tok[2]),
                "sb": base(tok[3]),
                "bb": base(tok[4]),
                "model": model,
                "w": w,
                "l": l,
            }
        )
    return fets


def identify_key_nets(spice_txt: str) -> dict[str, str]:
    """Identify key internal nets in flattened extracted pt_pll_ring by unique device signatures."""
    fets = parse_fets(spice_txt)
    nets: dict[str, str] = {}

    # 1. VFG: gate of XFL (nfet_03v3 w=8 l=1 connecting VDD and ATB_VCTRL)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 8.0 and f["l"] == 1.0:
            if {f["db"], f["sb"]} == {"VDD", "ATB_VCTRL"}:
                nets["VFG"] = f["gb"]
                nets["VFG_probe"] = f["g"]

    # 2. VFP: terminal of XPB (pfet_03v3 w=1.2 l=8.5, gate=VSS, one side=VFG)
    for f in fets:
        if f["model"] == "pfet_03v3" and f["w"] == 1.2 and f["l"] == 8.5:
            other = f["sb"] if f["db"] == nets.get("VFG") else f["db"]
            nets["VFP"] = other
            nets["VFP_probe"] = f["s"] if f["db"] == nets.get("VFG") else f["d"]

    # 3. LK & LHOLD: XLU is the unique pfet_03v3 w=0.75 l=4.0 (drain=LK, source=VDD, gate=LHOLD)
    for f in fets:
        if f["model"] == "pfet_03v3" and f["w"] == 0.75 and f["l"] == 4.0:
            lk = f["sb"] if f["db"] == "VDD" else f["db"]
            lk_p = f["s"] if f["db"] == "VDD" else f["d"]
            nets["LK"] = lk
            nets["LK_probe"] = lk_p
            nets["LHOLD"] = f["gb"]
            nets["LHOLD_probe"] = f["g"]

    # 3b. PENB: input to XLPENN (pt_t_nor2 with one input == HOLD; the other input is PENB!)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 1.0 and f["l"] == 0.28 and f["gb"] == "HOLD":
            lpen_b = f["sb"] if f["db"] == "VSS" else f["db"]
            nets["LPEN"] = lpen_b
            for g in fets:
                if g["model"] == "nfet_03v3" and g["w"] == 1.0 and g["l"] == 0.28 and lpen_b in (g["db"], g["sb"]) and g["gb"] != "HOLD":
                    nets["PENB"] = g["gb"]
                    nets["PENB_probe"] = g["g"]

    # 4. ENB: gate of XCLV (nfet_03v3 w=1.0 l=0.28 connecting ATB_VCTRL and VSS)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 1.0 and f["l"] == 0.28:
            if {f["db"], f["sb"]} == {"ATB_VCTRL", "VSS"}:
                nets["ENB"] = f["gb"]
                nets["ENB_probe"] = f["g"]

    # 5. DN & UP: charge-pump switches on ATB_VCTRL
    ps_net = None
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 1.0 and f["l"] == 0.28:
            if "ATB_VCTRL" in (f["db"], f["sb"]) and "VSS" not in (f["db"], f["sb"]):
                nets["DN"] = f["gb"]
                nets["DN_probe"] = f["g"]
        if f["model"] == "pfet_03v3" and f["w"] == 2.0 and f["l"] == 0.28:
            if "ATB_VCTRL" in (f["db"], f["sb"]) and "VDD" not in (f["db"], f["sb"]):
                nets["UPB"] = f["gb"]
                ps_net = f["sb"] if f["db"] == "ATB_VCTRL" else f["db"]
    if ps_net:
        for f in fets:
            if f["model"] == "pfet_03v3" and f["w"] == 2.0 and f["l"] == 0.28:
                if ps_net in (f["db"], f["sb"]) and "ATB_VCTRL" not in (f["db"], f["sb"]) and "VDD" not in (f["db"], f["sb"]):
                    nets["UP"] = f["gb"]
                    nets["UP_probe"] = f["g"]

    # 6. PEN: gate of XLDE (nfet_03v3 w=2.0 l=0.28 connecting LDS to VSS, LDS touches w=1.5 l=1.0)
    lds_cands = set()
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 1.5 and f["l"] == 1.0:
            if nets.get("LK") not in (f["db"], f["sb"]):
                lds_cands.update([f["db"], f["sb"]])
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 2.0 and f["l"] == 0.28:
            if "VSS" in (f["db"], f["sb"]):
                other = f["sb"] if f["db"] == "VSS" else f["db"]
                if other in lds_cands:
                    nets["PEN"] = f["gb"]
                    nets["PEN_probe"] = f["g"]

    # 7. LKQB: gate of XLOUT (pt_t_inv2 -> LOCK: pfet w=4u l=0.28u & nfet w=2u l=0.28u on LOCK)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 2.0 and f["l"] == 0.28:
            if {f["db"], f["sb"]} == {"LOCK", "VSS"}:
                nets["LKQB"] = f["gb"]
                nets["LKQB_probe"] = f["g"]

    # 8. LKB: shared output of Schmitt trigger (nfet/pfet w=2.0 l=0.28 with gate == LK and neither terminal on VDD/VSS)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 2.0 and f["l"] == 0.28 and f["gb"] == nets.get("LK"):
            if "VSS" not in (f["db"], f["sb"]):
                # One terminal is LSN (connects to VSS via XLSN1), the other is LKB (gate of XLSNF/XLSPF and XLF_P1 w=3.0!)
                for cand_b, cand_p in ((f["db"], f["d"]), (f["sb"], f["s"])):
                    if any(g["w"] == 3.0 and g["gb"] == cand_b for g in fets):
                        nets["LKB"] = cand_b
                        nets["LKB_probe"] = cand_p

    # 9. LKQ: XLF_P2 is the UNIQUE pfet_03v3 w=3.0 l=0.28 whose gate is LHOLD!
    #    One terminal is LFP (connects to XLF_P1 w=3.0 gate=LKB), the other is LKQ!
    for f in fets:
        if f["model"] == "pfet_03v3" and f["w"] == 3.0 and f["l"] == 0.28 and f["gb"] == nets.get("LHOLD"):
            for cand_b, cand_p in ((f["db"], f["d"]), (f["sb"], f["s"])):
                if not any(g["inst"] != f["inst"] and g["w"] == 3.0 and cand_b in (g["db"], g["sb"]) for g in fets):
                    nets["LKQ"] = cand_b
                    nets["LKQ_probe"] = cand_p

    # 9. HOLDS: XHF.Q (if named XHF.Q* in Magic flat netlist)
    for f in fets:
        for n_raw, n_b in ((f["d"], f["db"]), (f["g"], f["gb"]), (f["s"], f["sb"])):
            if n_b.lower() == "xhf.q":
                nets["HOLDS"] = n_b
                nets.setdefault("HOLDS_probe", n_raw)

    # 10. V11 ORUD (for V11 baseline conly)
    for f in fets:
        if f["model"] == "nfet_03v3" and f["w"] == 0.5 and f["l"] == 2.0:
            nets["ORUD"] = f["gb"]

    return nets


def pair_coupling_ff(spice_txt: str, net_a: str | None, net_b: str | None) -> float:
    if not net_a or not net_b:
        return 0.0
    target = tuple(sorted((net_a, net_b)))
    tot = 0.0
    for line in joined(spice_txt):
        if not line.startswith("C"):
            continue
        t = line.split()
        a, b = base(t[1]), base(t[2])
        if tuple(sorted((a, b))) == target:
            tot += val(t[3])
    return round(tot * 1e15, 4)


def net_ground_and_total_c_ff(spice_txt: str, net_a: str | None) -> dict[str, float]:
    if not net_a:
        return {"ground_ff": 0.0, "coupling_ff": 0.0, "total_ff": 0.0}
    gnd, cpl = 0.0, 0.0
    for line in joined(spice_txt):
        if not line.startswith("C"):
            continue
        t = line.split()
        a, b, c = base(t[1]), base(t[2]), val(t[3])
        if a == b:
            continue
        if a == net_a or b == net_a:
            other = b if a == net_a else a
            if other in ("VSS", "VSUBS", "0") or "FLOATING" in line:
                gnd += c
            else:
                cpl += c
    return {
        "ground_ff": round(gnd * 1e15, 3),
        "coupling_ff": round(cpl * 1e15, 3),
        "total_ff": round((gnd + cpl) * 1e15, 3),
    }


def resistor_distribution(spice_txt: str) -> dict:
    rvals = []
    for line in joined(spice_txt):
        if line.startswith("R"):
            rvals.append(val(line.split()[3]))
    rvals.sort()
    return {
        "count": len(rvals),
        "min_ohm": round(rvals[0], 6) if rvals else None,
        "max_ohm": round(rvals[-1], 3) if rvals else None,
        "sub_milliohm_count": sum(1 for r in rvals if r < 1e-3),
        "zero_ohm_count": sum(1 for r in rvals if r <= 0.0),
    }


def main() -> None:
    magic_bin = find_magic()
    top = "pt_pll_ring"
    tmp_root = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    with tempfile.TemporaryDirectory(prefix="v14-ring-rcx-", dir=tmp_root) as td:
        out = Path(td)
        (out / "c").mkdir()
        (out / "r").mkdir()
        shutil.copyfile(GDS, out / "c/in.gds")
        shutil.copyfile(GDS, out / "r/in.gds")

        common = f"""crashbackups stop
drc off
gds read in.gds
load {top}
flatten {top}_flat
load {top}_flat
select top cell
extract do capacitance
extract do coupling
"""
        tail = """ext2spice lvs
ext2spice hierarchy off
ext2spice format ngspice
ext2spice cthresh 0
ext2spice subcircuit top on
"""
        sel = "extresist threshold 0\nextresist mindelay 0\nextresist minresist 0\n"
        (out / "c/conly.tcl").write_text(
            common + "extract no resistance\nextract all\n" + tail + "ext2spice -o conly.spice\nquit -noprompt\n"
        )
        (out / "r/rc.tcl").write_text(
            common
            + f"""extract do resistance
extract all
ext2sim labels on
ext2sim
{sel}extresist ignore VSUBS
extresist simplify off
extresist all
"""
            + tail
            + "ext2spice rthresh 0\next2spice extresist on\next2spice -o full.rc.spice\nquit -noprompt\n"
        )

        env = os.environ.copy()
        env.update({"OMP_NUM_THREADS": "1", "PDK_ROOT": str(PDK_ROOT)})
        t0 = time.time()
        ver = subprocess.run(
            ["/bin/zsh", "-c", f"ulimit -n 1024 && {magic_bin} --version"],
            capture_output=True,
            text=True,
            env=env,
        ).stdout.strip()

        # Run conly and rc (<= 2 concurrent Magic processes!)
        p_c = subprocess.Popen(
            ["/bin/zsh", "-c", f"ulimit -n 1024 && {magic_bin} -dnull -noconsole -rcfile {MAGIC_RC} conly.tcl < /dev/null > ../conly.log 2>&1"],
            cwd=str(out / "c"),
            env=env,
        )
        p_r = subprocess.Popen(
            ["/bin/zsh", "-c", f"ulimit -n 1024 && {magic_bin} -dnull -noconsole -rcfile {MAGIC_RC} rc.tcl < /dev/null > ../rc.log 2>&1"],
            cwd=str(out / "r"),
            env=env,
        )
        rc_c = p_c.wait()
        rc_r = p_r.wait()
        dt = round(time.time() - t0, 2)

        assert rc_c == 0 and (out / "c/conly.spice").exists(), (out / "conly.log").read_text()[-1500:]
        assert rc_r == 0 and (out / "r/full.rc.spice").exists(), (out / "rc.log").read_text()[-1500:]

        shorted = [
            l.strip()
            for f in ("conly.log", "rc.log")
            for l in (out / f).read_text(errors="replace").splitlines()
            if "electrically shorted" in l
        ]
        if shorted:
            raise SystemExit("rcx: ports electrically shorted: " + "; ".join(sorted(set(shorted))))

        conly_raw = (out / "c/conly.spice").read_text()
        full_raw = (out / "r/full.rc.spice").read_text()
        fixed, info = fixcap(conly_raw, full_raw)
        fixed = re.sub(rf"\b{top}_flat\b", top, fixed)
        conly = re.sub(rf"\b{top}_flat\b", top, conly_raw)

        L = joined(fixed)
        k = next(i for i, l in enumerate(L) if l.lower().startswith(".subckt"))
        pf = L[k].split()[2:]
        pr = next(
            l.split()[2:]
            for l in joined(REF_EXT.read_text())
            if l.lower().startswith(f".subckt {top.lower()} ")
        )
        assert sorted(pr) == sorted(pf), f"port mismatch vs ref: {set(pr) ^ set(pf)}"
        L[k] = f".subckt {top} " + " ".join(pr)
        rc_text = "\n".join(L) + "\n"

        rdist = resistor_distribution(rc_text)
        assert rdist["sub_milliohm_count"] == 0 and rdist["zero_ohm_count"] == 0, f"Stiff resistors found: {rdist}"

        with open(OUT_RC_GZ, "wb") as raw_f:
            with gzip.GzipFile(filename="pll_ring_v14.rc.spice", mode="wb", fileobj=raw_f, mtime=0) as gz:
                gz.write(rc_text.encode("utf-8"))

        st, gcf = netstats(rc_text)
        _, gcr = netstats(conly)
        errs = sorted(((abs(gcf.get(n, 0) - x) / x, n) for n, x in gcr.items() if x > 1e-15), reverse=True)
        rn = set()
        for l in L:
            if l.startswith("R"):
                t = l.split()
                rn |= {base(t[1]), base(t[2])}
        routed = [n for n, c in gcr.items() if c > 2e-15 and n not in ("VSUBS",)]
        miss = sorted(((round(gcr[n] * 1e15, 1), n) for n in routed if n not in rn), reverse=True)

        v14_nets = identify_key_nets(rc_text)
        v14_conly_nets = identify_key_nets(conly)
        for req_k in ("VFG", "LK", "LKB", "LKQ", "LKQB", "ENB", "PEN", "PENB", "DN", "UP"):
            assert v14_nets.get(req_k), f"V14 key net {req_k} failed to resolve: {v14_nets}"

        dn_atb_v14_rc = pair_coupling_ff(rc_text, v14_nets.get("DN"), "ATB_VCTRL")
        dn_atb_v14_conly = pair_coupling_ff(conly, v14_conly_nets.get("DN"), "ATB_VCTRL")
        up_atb_v14_rc = pair_coupling_ff(rc_text, v14_nets.get("UP"), "ATB_VCTRL")
        lk_atb_v14_rc = pair_coupling_ff(rc_text, v14_nets.get("LK"), "ATB_VCTRL")
        enb_atb_v14_rc = pair_coupling_ff(rc_text, v14_nets.get("ENB"), "ATB_VCTRL")

        v11_cmp = {}
        if V11_CONLY.exists():
            v11_txt = V11_CONLY.read_text()
            v11_nets = identify_key_nets(v11_txt)
            for _k in ("DN", "UP", "ORUD", "ENB"):
                assert v11_nets.get(_k), f"V11 key net {_k} did not resolve"
            assert v11_nets["ORUD"] != v11_nets["ENB"]
            v11_cmp = {
                "v11_conly": str(V11_CONLY.relative_to(ROOT)),
                "dn_atb_vctrl_ff": pair_coupling_ff(v11_txt, v11_nets.get("DN"), "ATB_VCTRL"),
                "up_atb_vctrl_ff": pair_coupling_ff(v11_txt, v11_nets.get("UP"), "ATB_VCTRL"),
                "orud_atb_vctrl_ff": pair_coupling_ff(v11_txt, v11_nets.get("ORUD"), "ATB_VCTRL"),
                "enb_atb_vctrl_ff": pair_coupling_ff(v11_txt, v11_nets.get("ENB"), "ATB_VCTRL"),
            }

        rec = {
            "recipe": "diag",
            "magic_tool": f"Magic {ver}",
            "magic_selection": sel.strip().split("\n"),
            "extract_seconds": dt,
            "gds": str(GDS.relative_to(ROOT)),
            "gds_sha256": hashlib.sha256(GDS.read_bytes()).hexdigest(),
            "rc_spice_gz": str(OUT_RC_GZ.relative_to(ROOT)),
            "rc_spice_gz_sha256": hashlib.sha256(OUT_RC_GZ.read_bytes()).hexdigest(),
            "rc_spice_uncompressed_sha256": hashlib.sha256(rc_text.encode("utf-8")).hexdigest(),
            "rc_spice_bytes": len(rc_text),
            "top": top,
            "ports_count": len(pr),
            "ports_exact_order_match_ref": True,
            "supplies_resisted": "VDD" in rn or any(n.startswith("VDD") for n in rn),
            "resistor_hygiene": rdist,
            "fixcap": info,
            "stats": st,
            "coverage_routed": {
                "nets": len(routed),
                "with_r": len(routed) - len(miss),
                "without_r": miss[:20],
            },
            "ground_c_check": {
                "nets": len(errs),
                "max_rel_err": round(errs[0][0], 6) if errs else 0.0,
                "worst": [(n, round(e, 6)) for e, n in errs[:5]],
            },
            "key_extracted_nodes": v14_nets,
            "key_net_capacitance_ff": {
                "ATB_VCTRL": net_ground_and_total_c_ff(rc_text, "ATB_VCTRL"),
                "VFG": net_ground_and_total_c_ff(rc_text, v14_nets.get("VFG")),
                "LK": net_ground_and_total_c_ff(rc_text, v14_nets.get("LK")),
                "LKQ": net_ground_and_total_c_ff(rc_text, v14_nets.get("LKQ")),
                "DN": net_ground_and_total_c_ff(rc_text, v14_nets.get("DN")),
                "UP": net_ground_and_total_c_ff(rc_text, v14_nets.get("UP")),
            },
            "tim39_coupling_audit_ff": {
                "limit_dn_atb_vctrl_ff": 7.6,
                "v14_dn_atb_vctrl_rc_ff": dn_atb_v14_rc,
                "v14_dn_atb_vctrl_conly_ff": dn_atb_v14_conly,
                "v14_up_atb_vctrl_rc_ff": up_atb_v14_rc,
                "v14_lk_atb_vctrl_rc_ff": lk_atb_v14_rc,
                "v14_enb_atb_vctrl_rc_ff": enb_atb_v14_rc,
                "v11_baseline": v11_cmp,
                "tim39_non_regression_pass": dn_atb_v14_rc <= 7.6 and dn_atb_v14_conly <= 7.6,
            },
        }
        rec["pass"] = (
            rec["ports_exact_order_match_ref"]
            and rec["supplies_resisted"]
            and rdist["sub_milliohm_count"] == 0
            and rec["ground_c_check"]["max_rel_err"] <= 1e-4
            and rec["tim39_coupling_audit_ff"]["tim39_non_regression_pass"]
        )
        REC.parent.mkdir(parents=True, exist_ok=True)
        REC.write_text(json.dumps(rec, indent=2) + "\n")
        print(json.dumps(rec, indent=2))
        if not rec["pass"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
