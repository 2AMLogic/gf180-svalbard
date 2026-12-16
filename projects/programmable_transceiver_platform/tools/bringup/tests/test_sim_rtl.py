"""sim_rtl: the tb_bringup bench that sim_rtl.bench() builds from tb_top_modes.sv connects the DUT as intended.

The signals the bench connects itself (h2d_lb, h2d_pin_lb, ro) are declared before the DUT instantiation that uses them;
a tb_top_modes.sv whose instantiation drifted stops the build instead of silently connecting the wrong signals; and the
bench of each chip compiles with no iverilog diagnostic (no error, no port-width warning).

Run: python3 -m unittest discover -s projects/programmable_transceiver_platform/tools/bringup/tests
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sim_rtl                                                # noqa: E402


class Recorder:
    """subprocess stand-in for sim_rtl: every run() goes to the real one and its result is kept."""
    def __init__(self):
        self.results = []

    def run(self, *a, **k):
        r = subprocess.run(*a, **k); self.results.append(r); return r


class TestBenchText(unittest.TestCase):
    def test_bench_connected_signals_are_declared_before_the_dut_that_uses_them(self):
        for chip in ('rf', 'wired'):
            tb = sim_rtl.bench(chip)
            dut = tb.index('pt_digital_macro #(')
            for decl in ('wire h2d_lb;', 'wire [9:0] h2d_pin_lb;', 'reg ro = 0;'):
                self.assertEqual(tb.count(decl), 1, decl)
                self.assertLess(tb.index(decl), dut, f'pt_{chip}: {decl} declared after the DUT instantiation')
            self.assertIn('.h2d_clk(h2d_lb), .h2d_pin(h2d_pin_lb)', tb[dut:])
            self.assertIn(".fc_src({1'b0, aosc, 1'b0, ro, 2'b0})", tb[dut:])

    def test_stub_gets_the_macro_bus_up_to_its_generated_port_width(self):
        """The macro drives PT_ATB_W switch bits; the analog top of a chip only has that chip's leaves (generated stub)."""
        for chip, w in (('rf', (58, 58)), ('wired', (58, 60))):
            tb = sim_rtl.bench(chip)
            self.assertIn(f'.atb0_sw(atb0_sw[{w[0]-1}:0]), .atb1_sw(atb1_sw[{w[1]-1}:0]),', tb)
            self.assertIn('wire [`PT_ATB_W-1:0] atb0_sw, atb1_sw;', tb)      # the DUT connection is the full macro width

    def test_drifted_tb_top_modes_instantiation_fails_loudly(self):
        """Negative control of the drift guard: each text bench() keys on, changed, must stop the build."""
        src = (sim_rtl.TOP/'sim/tb_top_modes.sv').read_text()
        drifted = [(old, old.replace('(', '( ', 1)) for old, _ in sim_rtl.REWRITE] + [
            (sim_rtl.DUT, sim_rtl.DUT.replace(' #(', '  #(')),
            ('.atb1_sw(atb1_sw), .atb0_grp(atb0_grp), .rx_en_aux', '.atb1_sw(atb1_sw[59:0]), .atb0_grp(atb0_grp), .rx_en_aux')]
        for old, new in drifted:
            self.assertEqual(src.count(old), 1, old)
            with self.assertRaisesRegex(AssertionError, 'tb_top_modes instantiation changed'):
                sim_rtl.bench('rf', src.replace(old, new))


@unittest.skipUnless(shutil.which('iverilog'), 'iverilog not installed')
class TestBuild(unittest.TestCase):
    def test_both_chips_build_without_iverilog_diagnostics(self):
        for chip in ('rf', 'wired'):
            rec = Recorder()
            with self.subTest(chip=chip), tempfile.TemporaryDirectory() as w, patch.object(sim_rtl, 'subprocess', rec):
                self.assertTrue(sim_rtl.build(chip, Path(w)).is_file())
            self.assertEqual(len(rec.results), 1)
            self.assertEqual(rec.results[0].returncode, 0)
            self.assertEqual(rec.results[0].stderr, '')


if __name__ == '__main__':
    unittest.main()
