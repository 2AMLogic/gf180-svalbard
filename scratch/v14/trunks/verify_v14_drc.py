#!/usr/bin/env python3
"""Full-die foundry KLayout DRC verifier (`gf180mcu.drc`, variant `gf180mcuD`) for V14 pre-drawn trunks.

Runs the full-die GF180MCU foundry DRC rule decks (`all,-antenna,-density,-cup`, `antenna`, `cup`)
across the entire 3932 x 5122 um `pt_chip_top` die (`run_mode=deep`, `workers=1`, `threads=2`,
`OMP_NUM_THREADS=1`). If any deck reports non-zero markers on the unfilled V14 GDS, automatically
evaluates (or reuses cached) baseline `.lyrdb` on the read-only baseline unfilled GDS and verifies
`total_new_violations == 0`.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DEFAULT_KLAYOUT = Path("/Users/rwalters/.local/bin/klayout")
DEFAULT_DRC_DECK = Path(
    "/Users/rwalters/2am/gf180-svalbard/scratch/integration/signoff-gap/precheck/pdk_792ef67/drc/gf180mcu.drc"
)
DECK_SUITES: list[tuple[str, str]] = [
    ("main_beol_feol_mslot", "all,-antenna,-density,-cup"),
    ("antenna", "antenna"),
    ("cup", "cup"),
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_lyrdb(lyrdb_path: Path) -> tuple[dict[str, int], set[tuple[str, str, str]]]:
    cat_counts: dict[str, int] = collections.Counter()
    items_set: set[tuple[str, str, str]] = set()
    for _ev, elem in ET.iterparse(str(lyrdb_path), events=("end",)):
        if elem.tag == "item":
            cat_el = elem.find("category")
            cell_el = elem.find("cell")
            vals_el = elem.find("values")
            cname = (cat_el.text or "unknown").strip().strip("'\"") if cat_el is not None else "unknown"
            cell_name = (cell_el.text or "unknown").strip().strip("'\"") if cell_el is not None else "unknown"
            if vals_el is not None:
                vals = ";".join((v.text or "").strip() for v in vals_el.findall("value"))
            else:
                vals = ""
            cat_counts[cname] += 1
            items_set.add((cname, cell_name, vals))
            elem.clear()
    return dict(sorted(cat_counts.items())), items_set


def run_drc_deck(
    klayout_bin: Path,
    drc_deck: Path,
    gds_path: Path,
    report_path: Path,
    decks_expr: str,
    threads: int = 2,
) -> float:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    env = dict(os.environ, OMP_NUM_THREADS="1")
    cmd = [
        str(klayout_bin),
        "-b",
        "-zz",
        "-r",
        str(drc_deck),
        "-rd",
        f"input={gds_path}",
        "-rd",
        f"report={report_path}",
        "-rd",
        "variant=gf180mcuD",
        "-rd",
        "topcell=pt_chip_top",
        "-rd",
        "run_mode=deep",
        "-rd",
        "workers=1",
        "-rd",
        f"threads={threads}",
        "-rd",
        f"decks={decks_expr}",
    ]
    proc = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0 or not report_path.is_file():
        raise RuntimeError(
            f"KLayout DRC failed (rc={proc.returncode}, decks={decks_expr}) on {gds_path}:\n{proc.stdout[-4000:]}"
        )
    return round(time.time() - t0, 2)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--chip", required=True, choices=["rf", "wired"])
    ap.add_argument("--baseline-gds", required=True, type=Path)
    ap.add_argument("--v14-gds", required=True, type=Path)
    ap.add_argument("--work-dir", required=True, type=Path, help="Scratch directory under $TMPDIR for .lyrdb files")
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--klayout-bin", type=Path, default=DEFAULT_KLAYOUT)
    ap.add_argument("--drc-deck", type=Path, default=DEFAULT_DRC_DECK)
    ap.add_argument("--threads", type=int, default=2)
    args = ap.parse_args(argv)

    if args.threads < 1 or args.threads > 2:
        raise SystemExit("ERROR: --threads must be 1 or 2")

    t_all = time.time()
    base_sha = sha256_file(args.baseline_gds)
    v14_sha = sha256_file(args.v14_gds)
    deck_sha = sha256_file(args.drc_deck)

    suite_reports: dict[str, Any] = {}
    total_new = 0
    all_new_samples: list[dict[str, str]] = []

    for suite_name, decks_expr in DECK_SUITES:
        v14_lyrdb = args.work_dir / f"{args.chip}_v14_{v14_sha[:12]}_{suite_name}.lyrdb"
        if v14_lyrdb.is_file():
            v14_dt = 0.0
        else:
            v14_dt = run_drc_deck(
                klayout_bin=args.klayout_bin,
                drc_deck=args.drc_deck,
                gds_path=args.v14_gds,
                report_path=v14_lyrdb,
                decks_expr=decks_expr,
                threads=args.threads,
            )
        v14_cats, v14_items = parse_lyrdb(v14_lyrdb)

        base_dt = 0.0
        if len(v14_items) == 0:
            base_cats: dict[str, int] = {}
            new_items: set[tuple[str, str, str]] = set()
            resolved_count = 0
            baseline_checked = False
        else:
            base_lyrdb = args.work_dir / f"{args.chip}_base_{base_sha[:12]}_{suite_name}.lyrdb"
            if not base_lyrdb.is_file():
                base_dt = run_drc_deck(
                    klayout_bin=args.klayout_bin,
                    drc_deck=args.drc_deck,
                    gds_path=args.baseline_gds,
                    report_path=base_lyrdb,
                    decks_expr=decks_expr,
                    threads=args.threads,
                )
            base_cats, base_items = parse_lyrdb(base_lyrdb)
            new_items = v14_items - base_items
            resolved_count = len(base_items - v14_items)
            baseline_checked = True

        new_by_cat: dict[str, int] = collections.Counter(c for c, _cell, _v in new_items)
        samples = [
            {"category": c, "cell": cell, "value": v}
            for c, cell, v in sorted(new_items)[:25]
        ]
        total_new += len(new_items)
        all_new_samples.extend(samples)

        suite_reports[suite_name] = {
            "decks": decks_expr,
            "v14_total_items": len(v14_items),
            "v14_by_category": v14_cats,
            "baseline_checked": baseline_checked,
            "baseline_by_category": base_cats,
            "new_violations": len(new_items),
            "new_by_category": dict(sorted(new_by_cat.items())),
            "resolved_vs_baseline": resolved_count,
            "new_violation_samples": samples,
            "v14_elapsed_s": v14_dt,
            "baseline_elapsed_s": base_dt,
        }
        print(
            f"[DRC {args.chip}-v14 {suite_name}] v14_items={len(v14_items)}, "
            f"new_violations={len(new_items)} ({v14_dt}s)",
            flush=True,
        )

    out_doc = {
        "tool": "verify_v14_drc.py",
        "chip": f"pt_{args.chip}-v14",
        "variant": "gf180mcuD",
        "topcell": "pt_chip_top",
        "run_mode": "deep",
        "drc_deck": str(args.drc_deck),
        "drc_deck_sha256": deck_sha,
        "baseline_gds": str(args.baseline_gds),
        "baseline_sha256": base_sha,
        "v14_gds": str(args.v14_gds),
        "v14_sha256": v14_sha,
        "result": "PASS" if total_new == 0 else "FAIL",
        "total_new_violations": total_new,
        "suites": suite_reports,
        "elapsed_s": round(time.time() - t_all, 2),
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out_doc, indent=2) + "\n")
    print(
        f"Full-die DRC ({out_doc['chip']}): {out_doc['result']} | "
        f"total_new_violations={total_new} ({out_doc['elapsed_s']}s)",
        flush=True,
    )
    return 0 if total_new == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
