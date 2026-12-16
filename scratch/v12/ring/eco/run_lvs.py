#!/usr/bin/env python3
"""True Schematic-vs-Layout LVS + Seeded Negative Controls for pll_ring_v12.gds:
1. Extracts scratch/v12/ring/eco/pll_ring_v12.lvs.spice and pll_ring_v12.ext.spice via Magic 8.3.678.
2. Flattens projects/programmable_transceiver_platform/analog/timing/pll_ring.spice down to GF180
   primitives (+ the 20 pre-existing layout trunk antenna diodes DANT0..DANT19).
3. Runs Netgen LVS (gf180mcuD_setup.tcl) comparing pll_ring_v12.lvs.spice vs pll_ring.spice -> Circuits match uniquely.
4. Runs KLayout foundry gf180mcu.lvs comparing pll_ring_v12.gds vs pll_ring.spice CDL -> Congratulations! Netlists match.
5. Runs 3 seeded negative controls (neg_wiring: XLDE gate PEN->EN; neg_sizing: XLU l=4u->5u; neg_keeper:
     XLKP gate LKB->LK) on BOTH Netgen and KLayout LVS.
Writes scratch/v12/ring/records/lvs.json.
"""
import glob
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
TIMING = ROOT / "projects/programmable_transceiver_platform/analog/timing"
GDS = HERE / "pll_ring_v12.gds"
OUT_LVS_SPICE = HERE / "pll_ring_v12.lvs.spice"
OUT_EXT_SPICE = HERE / "pll_ring_v12.ext.spice"
REF_EXT_SPICE = TIMING / "generated/pll_ring.ext.spice"
SCH_SOURCE = TIMING / "pll_ring.spice"
REC = HERE.parent / "records/lvs.json"

KLAYOUT = os.environ.get("KLAYOUT_BIN", "/Users/rwalters/.local/bin/klayout")
NETGEN = os.environ.get("NETGEN_BIN", "/usr/local/bin/netgen")
PDK_ROOT = Path(os.environ.get("PDK_ROOT", "/Users/rwalters/pdks/pdk-root"))
MAGIC_RC = PDK_ROOT / "gf180mcuD/libs.tech/magic/gf180mcuD.magicrc"
NETGEN_SETUP = PDK_ROOT / "gf180mcuD/libs.tech/netgen/gf180mcuD_setup.tcl"
KL_LVS_DECK = PDK_ROOT / "gf180mcuD/libs.tech/klayout/tech/lvs/gf180mcu.lvs"

sys.path.insert(0, str(TIMING))
import netlist  # noqa: E402

# The 20 pre-existing trunk antenna diodes in published pt_pll_ring layout
# (netlist.py only allows X instances inside analog/timing/*.spice; timing_flow.with_antenna_diodes
# appends these placed DANT diodes when building the LVS schematic reference).
TRUNK_ANTENNA_DIODES = [
    ("DANT0", "N5", "2.3409", "6.12"),
    ("DANT1", "BANDB", "0.5625", "3"),
    ("DANT2", "N4", "2.3104", "6.08"),
    ("DANT3", "NXB", "1.6384", "5.12"),
    ("DANT4", "UPB", "0.36", "2.4"),
    ("DANT5", "PENB", "0.36", "2.4"),
    ("DANT6", "BAND", "1.8769", "5.48"),
    ("DANT7", "PFD.D.SR0", "0.36", "2.4"),
    ("DANT8", "EN", "0.36", "2.4"),
    ("DANT9", "N16", "1.3924", "4.72"),
    ("DANT10", "S16", "1.44", "4.8"),
    ("DANT11", "N16B", "2.0449", "5.72"),
    ("DANT12", "NX", "2.5921", "6.44"),
    ("DANT13", "REF", "3.5344", "7.52"),
    ("DANT14", "FB", "0.36", "2.4"),
    ("DANT15", "HOLD", "2.8224", "6.72"),
    ("DANT16", "VSS", "18.1476", "17.04"),
    ("DANT17", "S16", "0.36", "2.4"),
    ("DANT18", "VDD", "19.8025", "17.8"),
    ("DANT19", "N10", "3.3856", "7.36"),
]


def find_magic() -> str:
    if os.environ.get("MAGIC_BIN") and os.path.exists(os.environ["MAGIC_BIN"]):
        return os.environ["MAGIC_BIN"]
    tmp = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    cands = sorted(glob.glob(f"{tmp}/v12-ring-*/magic/bin/magic"))
    if cands:
        return cands[-1]
    return shutil.which("magic") or "magic"


def ensure_pmap_dir(wd: Path) -> Path:
    bdir = wd / "bin"
    bdir.mkdir(exist_ok=True)
    pm = bdir / "pmap"
    pm.write_text("#!/bin/sh\necho ' total          100000K                     '\n")
    pm.chmod(0o755)
    return bdir


def build_flat_schematics(mutation: str | None = None) -> tuple[str, str, dict]:
    """Flatten analog/timing/pll_ring.spice down to pure GF180 primitives + 20 trunk DANTs."""
    saved_macros = dict(netlist.MACROS)
    try:
        netlist.MACROS.clear()
        raw_txt = netlist.read_with_includes(SCH_SOURCE)
        if mutation == "neg_wiring":
            assert "XLDE LDS PEN VSS VSS nfet_03v3 w=2u l=0.28u" in raw_txt
            raw_txt = raw_txt.replace(
                "XLDE LDS PEN VSS VSS nfet_03v3 w=2u l=0.28u",
                "XLDE LDS EN VSS VSS nfet_03v3 w=2u l=0.28u",
                1,
            )
        elif mutation == "neg_sizing":
            assert "XLU LK PENB VDD VDD pfet_03v3 w=0.75u l=4u" in raw_txt
            raw_txt = raw_txt.replace(
                "XLU LK PENB VDD VDD pfet_03v3 w=0.75u l=4u",
                "XLU LK PENB VDD VDD pfet_03v3 w=0.75u l=5u",
                1,
            )
        elif mutation == "neg_keeper":
            # v12a: the HOLD keeper gate moved from LKB to LK (diode-connected, always on)
            assert "XLKP LK LKB VDD VDD pfet_03v3 w=0.42u l=4u" in raw_txt
            raw_txt = raw_txt.replace(
                "XLKP LK LKB VDD VDD pfet_03v3 w=0.42u l=4u",
                "XLKP LK LK VDD VDD pfet_03v3 w=0.42u l=4u",
                1,
            )
        subckts = netlist.parse(raw_txt)
        ports = subckts["pt_pll_ring"].ports
        devices = netlist.flatten(subckts, "pt_pll_ring")
    finally:
        netlist.MACROS.update(saved_macros)

    # Netgen SPICE format (X-wrapped subckt primitives + DANT area=... pj=...)
    ng_lines = [f".subckt pt_pll_ring {' '.join(ports)}"]
    for d in devices:
        ng_lines.append(d.spice())
    for dname, net, area, pj in TRUNK_ANTENNA_DIODES:
        ng_lines.append(f"{dname} VSS {net} diode_nd2ps_03v3 area={area}p pj={pj}u")
    ng_lines.append(".ends pt_pll_ring\n")

    # KLayout gf180mcu.lvs CDL format (M / R / D primitives)
    cdl_lines = [f".subckt pt_pll_ring {' '.join(ports)}"]
    counts: dict[str, int] = {}
    for d in devices:
        counts[d.model] = counts.get(d.model, 0) + 1
        if d.model.startswith("ppolyf"):
            p, n, b = d.nodes
            cdl_lines.append(f"R{d.name} {p} {n} {b} {d.model} W={d.w:g}u L={d.l:g}u")
        else:
            dr, g, s, b = d.nodes
            cdl_lines.append(f"M{d.name} {dr} {g} {s} {b} {d.model} w={d.w:g}u l={d.l:g}u")
    counts["diode_nd2ps_03v3"] = len(TRUNK_ANTENNA_DIODES)
    for dname, net, area, pj in TRUNK_ANTENNA_DIODES:
        cdl_lines.append(f"{dname} VSS {net} diode_nd2ps_03v3 A={area}p P={pj}u")
    cdl_lines.append(".ends pt_pll_ring\n")

    meta = {"ports": len(ports), "total_leaf_devices": len(devices) + len(TRUNK_ANTENNA_DIODES), "by_model": counts}
    return "\n".join(ng_lines), "\n".join(cdl_lines), meta


def subckt_ports(spice_text: str, top: str) -> list[str]:
    joined = []
    for raw in spice_text.splitlines():
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        if s.startswith("+") and joined:
            joined[-1] += " " + s[1:].strip()
        else:
            joined.append(s)
    for line in joined:
        tok = line.split()
        if len(tok) >= 2 and tok[0].lower() == ".subckt" and tok[1] == top:
            return tok[2:]
    return []


def run_magic_extract(wd: Path) -> dict:
    magic_bin = find_magic()
    shutil.copyfile(GDS, wd / "pll_ring_v12.gds")
    tcl = wd / "ex.tcl"
    tcl.write_text(
        "\n".join(
            [
                "crashbackups stop",
                "drc off",
                "gds read pll_ring_v12.gds",
                "load pt_pll_ring",
                "select top cell",
                "extract all",
                "ext2spice lvs",
                "ext2spice -o pll_ring_v12.lvs.spice",
                "ext2spice default",
                "ext2spice cthresh 0",
                "ext2spice -o pll_ring_v12.ext.spice",
                "quit -noprompt",
            ]
        )
        + "\n"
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
    p = subprocess.run(
        ["/bin/zsh", "-c", f"ulimit -n 1024 && {magic_bin} -dnull -noconsole -rcfile {MAGIC_RC} ex.tcl < /dev/null"],
        cwd=str(wd),
        capture_output=True,
        text=True,
        env=env,
    )
    dt = round(time.time() - t0, 2)
    assert p.returncode == 0 and (wd / "pll_ring_v12.lvs.spice").exists() and (wd / "pll_ring_v12.ext.spice").exists()
    shutil.copyfile(wd / "pll_ring_v12.lvs.spice", OUT_LVS_SPICE)
    shutil.copyfile(wd / "pll_ring_v12.ext.spice", OUT_EXT_SPICE)
    ext_ports = subckt_ports(OUT_EXT_SPICE.read_text(), "pt_pll_ring")
    ref_ports = subckt_ports(REF_EXT_SPICE.read_text(), "pt_pll_ring")
    return {
        "tool": f"Magic {ver}",
        "exit": p.returncode,
        "seconds": dt,
        "lvs_spice": str(OUT_LVS_SPICE.relative_to(ROOT)),
        "lvs_spice_sha256": hashlib.sha256(OUT_LVS_SPICE.read_bytes()).hexdigest(),
        "ext_spice": str(OUT_EXT_SPICE.relative_to(ROOT)),
        "ext_spice_sha256": hashlib.sha256(OUT_EXT_SPICE.read_bytes()).hexdigest(),
        "ports_count": len(ext_ports),
        "ports_exact_order_match_ref": ext_ports == ref_ports,
    }


def run_netgen(lay_spice: Path, sch_spice: Path, wd: Path, tag: str) -> dict:
    rpt = wd / f"netgen_{tag}.txt"
    cmd = [
        NETGEN,
        "-batch",
        "lvs",
        f"{lay_spice} pt_pll_ring",
        f"{sch_spice} pt_pll_ring",
        str(NETGEN_SETUP),
        str(rpt),
    ]
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(wd), capture_output=True, text=True, env=env)
    dt = round(time.time() - t0, 2)
    txt = rpt.read_text(errors="replace") if rpt.exists() else ""
    m_ver = re.search(r"Netgen\s+([\d.]+)", p.stdout + p.stderr)
    final_line = None
    for line in reversed(txt.splitlines()):
        if "Final result:" in line:
            final_line = line.strip()
            break
    prop_err = "property errors were found" in txt.lower()
    pin_fail = "failed pin matching" in txt.lower()
    unique = (final_line == "Final result: Circuits match uniquely.") and not prop_err and not pin_fail
    summary_block = []
    in_sum = False
    for line in txt.splitlines():
        if line.startswith("Subcircuit summary:"):
            in_sum = True
        if in_sum:
            summary_block.append(line)
            if line.startswith("Netlists ") or len(summary_block) > 20:
                break
    return {
        "tool": f"Netgen {m_ver.group(1)}" if m_ver else NETGEN,
        "exit": p.returncode,
        "seconds": dt,
        "final_result": final_line,
        "property_errors": prop_err,
        "pin_matching_failed": pin_fail,
        "unique_match": unique,
        "summary": summary_block,
    }


def run_klayout_lvs(gds: Path, cdl_path: Path, wd: Path, pmap_bin: Path, tag: str) -> dict:
    lvsdb = wd / f"kl_{tag}.lvsdb"
    cir = wd / f"kl_{tag}.cir"
    switches = {
        "input": str(gds),
        "topcell": "pt_pll_ring",
        "schematic": str(cdl_path),
        "report": str(lvsdb),
        "target_netlist": str(cir),
        "thr": "2",
        "run_mode": "flat",
        "metal_top": "11K",
        "metal_level": "5LM",
        "mim_option": "B",
        "mim_cap": "2",
        "poly_res": "1k",
        "lvs_sub": "VSS",
        "schematic_simplify": "false",
        "net_only": "false",
        "top_lvl_pins": "true",
        "combine": "true",
        "purge": "false",
        "purge_nets": "false",
        "verbose": "false",
    }
    cmd = [KLAYOUT, "-b", "-zz", "-r", str(KL_LVS_DECK)]
    for k, v in switches.items():
        cmd += ["-rd", f"{k}={v}"]
    env = os.environ.copy()
    env["OMP_NUM_THREADS"] = "1"
    env["PATH"] = f"{pmap_bin}:{env.get('PATH', '')}"
    t0 = time.time()
    ver = subprocess.run([KLAYOUT, "-v"], capture_output=True, text=True, env=env).stdout.strip()
    p = subprocess.run(cmd, cwd=str(wd), capture_output=True, text=True, env=env)
    dt = round(time.time() - t0, 2)
    out = p.stdout + p.stderr
    matched = "INFO : Congratulations! Netlists match." in out
    err_lines = [l.strip() for l in out.splitlines() if "INFO :" in l or "ERROR :" in l]
    return {
        "tool": ver,
        "exit": p.returncode,
        "seconds": dt,
        "netlists_match": matched,
        "messages": err_lines[-10:],
    }


def main() -> None:
    tmp_root = os.environ.get("TMPDIR", "/tmp").rstrip("/")
    with tempfile.TemporaryDirectory(prefix="v12-ring-lvs-", dir=tmp_root) as td:
        wd = Path(td)
        pmap_bin = ensure_pmap_dir(wd)

        extract_rec = run_magic_extract(wd)

        ng_true, cdl_true, sch_meta = build_flat_schematics(None)
        sch_true_p = wd / "pt_pll_ring.sch.spice"
        cdl_true_p = wd / "pt_pll_ring.cdl"
        sch_true_p.write_text(ng_true)
        cdl_true_p.write_text(cdl_true)

        netgen_true = run_netgen(OUT_LVS_SPICE, sch_true_p, wd, "true")
        klayout_true = run_klayout_lvs(GDS, cdl_true_p, wd, pmap_bin, "true")

        # Seeded negative control 1: wiring mutation (XLDE gate PEN -> EN)
        ng_nw, cdl_nw, _ = build_flat_schematics("neg_wiring")
        sch_nw_p, cdl_nw_p = wd / "neg_wiring.sch.spice", wd / "neg_wiring.cdl"
        sch_nw_p.write_text(ng_nw)
        cdl_nw_p.write_text(cdl_nw)
        netgen_nw = run_netgen(OUT_LVS_SPICE, sch_nw_p, wd, "neg_wiring")
        klayout_nw = run_klayout_lvs(GDS, cdl_nw_p, wd, pmap_bin, "neg_wiring")

        # Seeded negative control 2: sizing mutation (XLU l=4u -> l=5u)
        ng_ns, cdl_ns, _ = build_flat_schematics("neg_sizing")
        sch_ns_p, cdl_ns_p = wd / "neg_sizing.sch.spice", wd / "neg_sizing.cdl"
        sch_ns_p.write_text(ng_ns)
        cdl_ns_p.write_text(cdl_ns)
        netgen_ns = run_netgen(OUT_LVS_SPICE, sch_ns_p, wd, "neg_sizing")
        klayout_ns = run_klayout_lvs(GDS, cdl_ns_p, wd, pmap_bin, "neg_sizing")

        # Seeded negative control 3 (v12a): the HOLD keeper's gate LKB -> LK
        ng_nk, cdl_nk, _ = build_flat_schematics("neg_keeper")
        sch_nk_p, cdl_nk_p = wd / "neg_keeper.sch.spice", wd / "neg_keeper.cdl"
        sch_nk_p.write_text(ng_nk)
        cdl_nk_p.write_text(cdl_nk)
        netgen_nk = run_netgen(OUT_LVS_SPICE, sch_nk_p, wd, "neg_keeper")
        klayout_nk = run_klayout_lvs(GDS, cdl_nk_p, wd, pmap_bin, "neg_keeper")

        res = {
            "block": "pt_pll_ring",
            "gds": str(GDS.relative_to(ROOT)),
            "gds_sha256": hashlib.sha256(GDS.read_bytes()).hexdigest(),
            "schematic_source": str(SCH_SOURCE.relative_to(ROOT)),
            "schematic_sha256": hashlib.sha256(SCH_SOURCE.read_bytes()).hexdigest(),
            "vfloor_source": "projects/programmable_transceiver_platform/analog/timing/vfloor.spice",
            "vfloor_sha256": hashlib.sha256((TIMING / "vfloor.spice").read_bytes()).hexdigest(),
            "schematic_census": sch_meta,
            "magic_extract": extract_rec,
            "netgen_lvs": netgen_true,
            "klayout_lvs": klayout_true,
            "negative_controls": {
                "neg_wiring_XLDE_gate_PEN_to_EN": {
                    "netgen_rejected": not netgen_nw["unique_match"],
                    "klayout_rejected": not klayout_nw["netlists_match"],
                    "netgen_final": netgen_nw["final_result"],
                    "klayout_messages": klayout_nw["messages"],
                },
                "neg_sizing_XLU_L_4u_to_5u": {
                    "netgen_rejected": not netgen_ns["unique_match"],
                    "klayout_rejected": not klayout_ns["netlists_match"],
                    "netgen_final": netgen_ns["final_result"],
                    "netgen_property_errors": netgen_ns["property_errors"],
                    "klayout_messages": klayout_ns["messages"],
                },
                "neg_keeper_XLKP_gate_LKB_to_LK": {
                    "netgen_rejected": not netgen_nk["unique_match"],
                    "klayout_rejected": not klayout_nk["netlists_match"],
                    "netgen_final": netgen_nk["final_result"],
                    "klayout_messages": klayout_nk["messages"],
                },
            },
        }
        res["pass"] = (
            extract_rec["ports_exact_order_match_ref"]
            and netgen_true["unique_match"]
            and klayout_true["netlists_match"]
            and res["negative_controls"]["neg_wiring_XLDE_gate_PEN_to_EN"]["netgen_rejected"]
            and res["negative_controls"]["neg_wiring_XLDE_gate_PEN_to_EN"]["klayout_rejected"]
            and res["negative_controls"]["neg_sizing_XLU_L_4u_to_5u"]["netgen_rejected"]
            and res["negative_controls"]["neg_sizing_XLU_L_4u_to_5u"]["klayout_rejected"]
            and res["negative_controls"]["neg_keeper_XLKP_gate_LKB_to_LK"]["netgen_rejected"]
            and res["negative_controls"]["neg_keeper_XLKP_gate_LKB_to_LK"]["klayout_rejected"]
        )
        REC.parent.mkdir(parents=True, exist_ok=True)
        REC.write_text(json.dumps(res, indent=2) + "\n")
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
