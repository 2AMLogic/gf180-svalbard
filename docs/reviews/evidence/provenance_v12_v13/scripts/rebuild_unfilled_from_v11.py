#!/usr/bin/env python3
"""Deterministically rebuild pt_rf-v12 (841d0635...) and pt_wired-v13 (91ce0954...) unfilled GDS
from the published pt_rf-v11 (e13e3525...) / pt_wired-v11 (bfc44723...) filled GDS releases and the
macro GDS files committed at tags pt_rf-v12 (7830c989) and pt_wired-v13 (ad042d5e).

Usage:
  python3 rebuild_unfilled_from_v11.py --chip rf \
    --v11-gds pt_rf-v11/pt_chip_top.gds \
    --repo /path/to/gf180-svalbard \
    --out-gds pt_rf_v12_unfilled.gds

  python3 rebuild_unfilled_from_v11.py --chip wired \
    --v11-gds pt_wired-v11/pt_chip_top.gds \
    --repo /path/to/gf180-svalbard \
    --out-gds pt_wired_v13_unfilled.gds
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
from pathlib import Path

try:
    import klayout.db as pya
except ImportError:
    import pya  # type: ignore

TOP_KEEPOUT_LAYERS = [(152, 5), (151, 5), (111, 5)]

SPECS = {
    "rf": {
        "v11_filled_sha256": "e13e35256ebcd9a8748b64235be08c89abea54f7c031a42d619004b8edfe687b",
        "v11_unfilled_sha256": "d18467c63650eb33b0c956d12c0dd2f54a4fef5f876d1295dd54c835b0f762bf",
        "target_unfilled_sha256": "841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8",
        "swaps": [
            (
                "pt_bbfilter_i",
                "projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_i.gds",
                "157c104431f9ba221012f63616a532f409d84ac1ccee8f9e592ae0f39e514d31",
            ),
            (
                "pt_bbfilter_q",
                "projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_q.gds",
                "6a613b53ea113cadd7ee4345bae5b90021203bde9cf08554b110f5d56be99bd3",
            ),
        ],
    },
    "wired": {
        "v11_filled_sha256": "bfc44723283e92f11f95fa3b7475d339b9f665048ac1a28e8f792cbdf25353c2",
        "v11_unfilled_sha256": "92e3b8742ae8bde3b82ae6401e4f1d3f7891355a0d5b9ecbf9ac995e149e619d",
        "target_unfilled_sha256": "91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331",
        "swaps": [
            (
                "pt_slicer",
                "projects/programmable_transceiver_platform/analog/wired_rx/generated/slicer.gds",
                "accaa4173fda6b9b671a2c1ff39538ecd70b9d0bd73a0d9513874ec5c5a3f10e",
            ),
        ],
    },
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_macro_bytes(repo: Path, rel_gds: str) -> bytes:
    p = repo / rel_gds
    if p.is_file():
        return p.read_bytes()
    gz = repo / (rel_gds + ".gz")
    if gz.is_file():
        return gzip.decompress(gz.read_bytes())
    raise FileNotFoundError(f"neither {p} nor {gz} exists")


def save_no_ts(ly: pya.Layout, out: Path) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    opts = pya.SaveLayoutOptions()
    opts.gds2_write_timestamps = False
    ly.write(str(out), opts)
    return sha256_file(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chip", choices=("rf", "wired"), required=True)
    ap.add_argument("--v11-gds", type=Path, required=True, help="pt_chip_top.gds (or .gds.gz) from pt_{rf,wired}-v11")
    ap.add_argument("--repo", type=Path, required=True, help="Repository checkout at pt_rf-v12 or pt_wired-v13")
    ap.add_argument("--out-gds", type=Path, required=True, help="Output unfilled pt_chip_top.gds")
    args = ap.parse_args()

    spec = SPECS[args.chip]
    v11_path = args.v11_gds
    tmp_unpacked: Path | None = None
    if v11_path.name.endswith(".gz"):
        raw = gzip.decompress(v11_path.read_bytes())
        got_v11 = sha256_bytes(raw)
        tmp_unpacked = args.out_gds.parent / f"._tmp_v11_{args.chip}.gds"
        tmp_unpacked.parent.mkdir(parents=True, exist_ok=True)
        tmp_unpacked.write_bytes(raw)
        v11_read_path = tmp_unpacked
    else:
        got_v11 = sha256_file(v11_path)
        v11_read_path = v11_path
    assert got_v11 == spec["v11_filled_sha256"], f"v11 filled SHA mismatch: {got_v11} != {spec['v11_filled_sha256']}"

    ly = pya.Layout(True)
    ly.read(str(v11_read_path))
    if tmp_unpacked is not None:
        tmp_unpacked.unlink(missing_ok=True)
    top = ly.cell("pt_chip_top")
    assert top is not None

    # 1. Unfill signed v11 layout (clear top keep-out markers + prune *_FILL trees + empty datatype-4/marker layers)
    for L, D in TOP_KEEPOUT_LAYERS:
        li = ly.find_layer(L, D)
        if li is not None:
            top.shapes(li).clear()
    for c in list(ly.each_cell()):
        if c.name.endswith("_FILL"):
            ly.prune_cell(c.cell_index(), -1)
    for li in list(ly.layer_indexes()):
        inf = ly.get_info(li)
        if inf.datatype == 4 and all(c.shapes(li).size() == 0 for c in ly.each_cell()):
            ly.delete_layer(li)
    for L, D in TOP_KEEPOUT_LAYERS:
        li = ly.find_layer(L, D)
        if li is not None and all(c.shapes(li).size() == 0 for c in ly.each_cell()):
            ly.delete_layer(li)

    # Round-trip v11 unfilled GDS (verifying intermediate unfilled digest)
    tmp_unfilled = args.out_gds.parent / f"._tmp_v11_unfilled_{args.chip}.gds"
    v11_unfilled_sha = save_no_ts(ly, tmp_unfilled)
    assert v11_unfilled_sha == spec["v11_unfilled_sha256"], (
        f"v11 unfilled SHA mismatch: {v11_unfilled_sha} != {spec['v11_unfilled_sha256']}"
    )

    ly2 = pya.Layout(True)
    ly2.read(str(tmp_unfilled))
    tmp_unfilled.unlink(missing_ok=True)

    # 2. Swap target macro cell(s) in place with <macro>__ subcell namespace prefixing
    for mname, rel_gds, want_msha in spec["swaps"]:
        mbytes = resolve_macro_bytes(args.repo, rel_gds)
        got_msha = sha256_bytes(mbytes)
        assert got_msha == want_msha, f"{mname} SHA mismatch: {got_msha} != {want_msha}"
        tmp_m = args.out_gds.parent / f"._tmp_{mname}.gds"
        tmp_m.write_bytes(mbytes)
        m_ly = pya.Layout(True)
        m_ly.read(str(tmp_m))
        tmp_m.unlink(missing_ok=True)
        m_top = m_ly.top_cell()
        assert m_top.name == mname
        for ci in list(m_top.called_cells()):
            ch = m_ly.cell(ci)
            if not ch.name.startswith(mname + "__"):
                ch.name = f"{mname}__{ch.name}"

        c_chip = ly2.cell(mname)
        assert c_chip is not None
        assert c_chip.bbox() == m_top.bbox(), f"{mname}: bbox changed"
        c_chip.prune_subcells(-1)
        c_chip.clear()
        c_chip.copy_tree(m_top)

    out_sha = save_no_ts(ly2, args.out_gds)
    print(f"{args.chip}: v11_unfilled={v11_unfilled_sha} -> target_unfilled={out_sha}")
    assert out_sha == spec["target_unfilled_sha256"], (
        f"target unfilled SHA mismatch: {out_sha} != {spec['target_unfilled_sha256']}"
    )
    print("EXACT SHA-256 MATCH VERIFIED")


if __name__ == "__main__":
    main()
