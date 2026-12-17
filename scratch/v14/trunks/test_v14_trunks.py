#!/usr/bin/env python3
"""Unit, negative-control, static-DRC, and evidence-gate tests for V14 pre-drawn trunks."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import klayout.db as db

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import apply_rf_v14_trunks as ARF  # noqa: E402
import apply_wired_v14_trunks as AWI  # noqa: E402
import mesh_em_solver as MES  # noqa: E402
import verify_v14_xor_and_isolation as VXOR  # noqa: E402


class TestV14PredrawnTrunks(unittest.TestCase):
    def test_mesh_em_solver_analytic_accuracy(self) -> None:
        """2D mesh solver matches closed-form sheet + via resistance and DRM 14.2 110 C EM limits."""
        # 100 um x 10 um Metal5 bar (10 squares * 0.06 ohm/sq = 0.600 ohm) + 10 Via4 cuts (4.5 / 10 = 0.450 ohm)
        m5 = db.Region(db.Box(0, 0, 100_000, 10_000))
        m4 = db.Region(db.Box(98_000, 0, 100_000, 10_000))
        v4 = db.Region([db.Box(98_870, 370 + i * 1000, 99_130, 630 + i * 1000) for i in range(10)])
        mesh = MES.build_net_mesh(
            metals={"M4": m4, "M5": m5},
            vias={"V4": v4},
            terminals={
                "SRC": [("M5", db.Box(0, 0, 100, 10_000))],
                "LOAD": [("M4", db.Box(99_900, 0, 100_000, 10_000))],
            },
        )
        res = MES.solve_resistance_and_em(mesh, ["SRC"], {"LOAD": 2.8}, corner="tlef")
        self.assertAlmostEqual(res["pairwise_r_ohm"]["LOAD"], 1.044, delta=0.03)
        self.assertAlmostEqual(res["max_via_utilization_110C"], 1.0, delta=0.03)
        self.assertAlmostEqual(
            res["worst_metal_by_layer"]["M5"]["utilization_110C"],
            2.8 / (10.0 * 2.2),
            delta=0.005,
        )
        self.assertAlmostEqual(
            res["worst_metal_by_layer"]["M4"]["utilization_110C"],
            2.8 / (10.0 * 1.0),
            delta=0.005,
        )

    def test_applicator_determinism_and_sha256_guard(self) -> None:
        """Both RF and Wired applicators produce bit-identical GDS SHA-256 across runs and reject bad input hashes."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            in_gds = tdp / "synth_base.gds"
            ly = db.Layout()
            ly.dbu = 0.001
            top = ly.create_cell("pt_chip_top")
            dland = ly.create_cell("pt_direct_land")
            ibar = ly.create_cell("pt_island_bar")
            top.insert(db.CellInstArray(dland.cell_index(), db.Trans()))
            top.insert(db.CellInstArray(ibar.cell_index(), db.Trans()))
            top.shapes(ly.layer(34, 0)).insert(db.Box(0, 0, 5000, 1000))
            opts = db.SaveLayoutOptions()
            opts.gds2_write_timestamps = False
            ly.write(str(in_gds), opts)

            spec = {
                "cells": {
                    "pt_island_bar": {
                        "M4": [[10_000, 10_000, 20_000, 15_000]],
                        "M5": [[10_000, 10_000, 20_000, 15_000]],
                        "V4": [[11_000, 11_000, 11_260, 11_260], [11_620, 11_000, 11_880, 11_260]],
                    }
                }
            }
            geom_json = tdp / "geom.json"
            geom_json.write_text(json.dumps(spec))

            for mod in (ARF, AWI):
                out1 = tdp / f"{mod.__name__}_1.gds"
                out2 = tdp / f"{mod.__name__}_2.gds"
                r1 = mod.apply_coordinate_pinned_trunks(in_gds, out1, geom_json, expected_input_sha256=None)
                r2 = mod.apply_coordinate_pinned_trunks(in_gds, out2, geom_json, expected_input_sha256=None)
                self.assertEqual(r1["output_sha256"], r2["output_sha256"])
                self.assertEqual(out1.read_bytes(), out2.read_bytes())

                with self.assertRaises(ValueError):
                    mod.apply_coordinate_pinned_trunks(
                        in_gds, out1, geom_json, expected_input_sha256="0" * 64
                    )

    def test_xor_verifier_catches_non_target_perturbation_and_erasure(self) -> None:
        """XOR gate passes exact spec edits and fails 10 nm rogue shapes or baseline erasures."""
        ly_b = db.Layout()
        ly_b.dbu = 0.001
        top_b = ly_b.create_cell("pt_chip_top")
        ib_b = ly_b.create_cell("pt_island_bar")
        top_b.insert(db.CellInstArray(ib_b.cell_index(), db.Trans()))
        top_b.shapes(ly_b.layer(34, 0)).insert(db.Box(0, 0, 2000, 500))
        ib_b.shapes(ly_b.layer(81, 0)).insert(db.Box(5000, 5000, 8000, 8000))

        cells_spec = {"pt_island_bar": {"M5": [[8000, 5000, 12000, 8000]]}}

        ly_v = ly_b.dup()
        ly_v.cell("pt_island_bar").shapes(ly_v.layer(81, 0)).insert(db.Box(8000, 5000, 12000, 8000))

        clean = VXOR.verify_layouts(ly_b, ly_v, cells_spec)
        self.assertTrue(clean["pass"])
        self.assertEqual(clean["total_xor_outside_drawn_trunks_dbu2"], 0)

        # Negative control 1: 10x10 nm rogue Metal1 shape
        ly_bad1 = ly_v.dup()
        ly_bad1.cell("pt_chip_top").shapes(ly_bad1.layer(34, 0)).insert(db.Box(50_000, 50_000, 50_010, 50_010))
        bad1 = VXOR.verify_layouts(ly_b, ly_bad1, cells_spec)
        self.assertFalse(bad1["pass"])
        self.assertEqual(bad1["total_xor_outside_drawn_trunks_dbu2"], 100)

        # Negative control 2: 10x10 nm rogue Metal5 shape outside spec
        ly_bad2 = ly_v.dup()
        ly_bad2.cell("pt_island_bar").shapes(ly_bad2.layer(81, 0)).insert(db.Box(20_000, 20_000, 20_010, 20_010))
        bad2 = VXOR.verify_layouts(ly_b, ly_bad2, cells_spec)
        self.assertFalse(bad2["pass"])
        self.assertEqual(bad2["total_xor_outside_drawn_trunks_dbu2"], 100)

        # Negative control 3: baseline Metal5 erased
        ly_bad3 = ly_v.dup()
        ly_bad3.cell("pt_island_bar").shapes(ly_bad3.layer(81, 0)).clear()
        ly_bad3.cell("pt_island_bar").shapes(ly_bad3.layer(81, 0)).insert(db.Box(8000, 5000, 12000, 8000))
        bad3 = VXOR.verify_layouts(ly_b, ly_bad3, cells_spec)
        self.assertFalse(bad3["pass"])
        self.assertGreater(bad3["total_xor_outside_drawn_trunks_dbu2"], 0)

    def test_geometry_json_static_drc_invariants(self) -> None:
        """Committed RF & Wired geometry JSONs satisfy integer DBU, 260 nm via cut, V*.2b >=360 nm, and MSLOT <=30 um."""
        for fn in ("rf_v14_trunks_geometry.json", "wired_v14_trunks_geometry.json"):
            p = HERE / fn
            if not p.exists():
                self.skipTest(f"{fn} not generated yet")
            doc = json.loads(p.read_text())
            self.assertIn("cells", doc)
            for cname, ldict in doc["cells"].items():
                for lname, boxes in ldict.items():
                    self.assertGreater(len(boxes), 0, f"Empty layer {cname}.{lname} in {fn}")
                    reg = db.Region()
                    for b in boxes:
                        self.assertEqual(len(b), 4)
                        x0, y0, x1, y1 = b
                        self.assertTrue(all(isinstance(v, int) for v in b))
                        self.assertTrue(all(v % 5 == 0 for v in b), f"Off-5nm coordinate in {fn} {cname}.{lname}: {b}")
                        self.assertGreater(x1, x0)
                        self.assertGreater(y1, y0)
                        if lname.startswith("V"):
                            self.assertEqual(x1 - x0, 260, f"Non-260nm via width in {fn} {cname}.{lname}: {b}")
                            self.assertEqual(y1 - y0, 260, f"Non-260nm via height in {fn} {cname}.{lname}: {b}")
                        reg.insert(db.Box(x0, y0, x1, y1))
                    if lname.startswith("V"):
                        # Internal cut-to-cut spacing >= 360 nm (GF180 V*.2b)
                        self.assertTrue(
                            reg.space_check(360).is_empty(),
                            f"V*.2b <360 nm internal via spacing violation in {fn} {cname}.{lname}",
                        )
                    else:
                        # Exact GF180MCU foundry mslot.rb lines 51-66 MSLOT.1 formula
                        # (metal_drawn_large - via_below.sized(0.2um) - via_above.sized(0.2um)):
                        via_adj = {"M2": ("V2",), "M3": ("V2", "V3"), "M4": ("V3", "V4"), "M5": ("V4",)}
                        via_relief = db.Region()
                        for vname in via_adj.get(lname, ()):
                            for vb in ldict.get(vname, []):
                                via_relief.insert(db.Box(*vb))
                        metal_large = (
                            reg.merged()
                            .sized(0, -15_000, 2)
                            .sized(-15_000, 0, 2)
                            .sized(0, 15_000, 2)
                            .sized(15_000, 0, 2)
                        )
                        if not via_relief.is_empty():
                            metal_large = metal_large - via_relief.sized(200, 2)
                        trig = metal_large.sized(0, -15_000, 2).sized(-15_000, 0, 2)
                        self.assertTrue(
                            trig.is_empty(),
                            f"Unslotted >30x30 um metal plate in {fn} {cname}.{lname}: {trig.bbox()}",
                        )

    def test_signoff_evidence_assertions(self) -> None:
        """All signoff evidence JSONs meet resistance, skew, 110 C EM, XOR, DRC, and K1/K2/LVS gates."""
        ev = HERE / "evidence"
        if not (ev / "rf_v14_resistance_and_em.json").exists():
            self.skipTest("Signoff evidence JSONs not generated yet")

        # 1. RF R & 110 C EM
        rf_em = json.loads((ev / "rf_v14_resistance_and_em.json").read_text())["v14"]
        for pin in ("lna.VDD", "bbfilter_i.VDD", "bbfilter_q.VDD", "rxmix_i.VDD", "rxmix_q.VDD"):
            r_val = rf_em["RAIL_rf_rx"]["tlef"]["pairwise_r_ohm"][pin]
            self.assertIsNotNone(r_val)
            self.assertLessEqual(r_val, 2.5, f"RAIL_rf_rx {pin} R={r_val} > 2.5 ohm")
        self.assertTrue(rf_em["RAIL_rf_rx"]["tlef"]["em_110C_pass"])
        self.assertTrue(rf_em["RAIL_rf_rx"]["tlef_5p5mA_mix"]["em_110C_pass"])

        for pin in ("rxmix_i.VSS", "rxmix_q.VSS", "bbfilter_i.VSS", "bbfilter_q.VSS"):
            r_vss = rf_em["VSS_straps"][pin]["tlef"]["pairwise_r_ohm"][pin]
            self.assertLessEqual(r_vss, 0.8, f"VSS strap {pin} R={r_vss} > 0.8 ohm")
            self.assertTrue(rf_em["VSS_straps"][pin]["tlef"]["em_110C_pass"])

        for pin in ("lo_txbuf.VDD", "rfdriver.VDD", "txmix_i.VDD", "txmix_q.VDD", "txsum.VDD"):
            r_tx = rf_em["RAIL_rf_tx"]["tlef"]["pairwise_r_ohm"][pin]
            self.assertIsNotNone(r_tx)
            self.assertLessEqual(r_tx, 1.5, f"RAIL_rf_tx {pin} R={r_tx} > 1.5 ohm")
        self.assertTrue(rf_em["RAIL_rf_tx"]["tlef"]["em_110C_pass"])

        # 2. Wired R, WTX-08 skew & 110 C EM
        w_em = json.loads((ev / "wired_v14_resistance_and_em.json").read_text())["v14"]
        self.assertTrue(w_em["RAIL_wired_tx"]["tlef"]["em_110C_pass"])
        self.assertTrue(w_em["VREG_TX"]["tlef"]["em_110C_pass"])
        for sig, ppin in (
            ("TX_MAIN_P", "pad_wire_tx.MAIN_P"),
            ("TX_MAIN_N", "pad_wire_tx.MAIN_N"),
            ("TX_POST_P", "pad_wire_tx.POST_P"),
            ("TX_POST_N", "pad_wire_tx.POST_N"),
        ):
            r_hot = w_em["WTX08_diff_trunks"][sig]["port_hot_110C"]["pairwise_r_ohm"][ppin]
            self.assertLess(r_hot, 60.0, f"WTX-08 {sig} hot_110C R={r_hot} >= 60 ohm")
        self.assertLessEqual(w_em["WTX08_skew_summary_ohm"]["MAIN_port_tlef_skew_ohm"], 0.5)
        self.assertLessEqual(w_em["WTX08_skew_summary_ohm"]["POST_port_tlef_skew_ohm"], 0.5)

        # 3. XOR, DRC, Connectivity/LVS (all 6 full-die evidence JSONs required!)
        for chip in ("rf", "wired"):
            xor_p = ev / f"{chip}_v14_xor_isolation.json"
            drc_p = ev / f"{chip}_v14_drc_summary.json"
            con_p = ev / f"{chip}_v14_connectivity_lvs.json"
            self.assertTrue(xor_p.is_file(), f"Missing {xor_p}")
            self.assertTrue(drc_p.is_file(), f"Missing {drc_p}")
            self.assertTrue(con_p.is_file(), f"Missing {con_p}")

            xdoc = json.loads(xor_p.read_text())
            self.assertEqual(xdoc["result"], "PASS")
            self.assertEqual(xdoc["verification"]["total_xor_outside_drawn_trunks_dbu2"], 0)
            self.assertTrue(xdoc["negative_control"]["negctl_caught"])

            ddoc = json.loads(drc_p.read_text())
            self.assertEqual(ddoc["result"], "PASS")
            self.assertEqual(ddoc["total_new_violations"], 0)

            cdoc = json.loads(con_p.read_text())
            self.assertEqual(cdoc["result"], "PASS")


if __name__ == "__main__":
    unittest.main()
