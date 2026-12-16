"""v11_v12_bringup: every guardrail and SPI transaction sequence is asserted on the log of a fake SPI (32 SCLK per
transfer), each with a negative control.

MODEL STATUS: the sampler and pt_cdr models below are models of the issue's test scenario (-36 mV on D0..3, -66 mV on
E0..3: 0.15 mV per trim code, mid-scale 512 = 0 mV; 1/8 vote per cdr.ac3.otr code), not a measured or simulated silicon
result. No silicon-performance claim may be drawn from these tests.

Run: python3 -m unittest discover -s projects/programmable_transceiver_platform/tools/bringup/tests
"""
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import v11_v12_bringup as b                               # noqa: E402
from regs import FIELDS, MAP, REGS, Regs, CommitError     # noqa: E402

A_COMMIT, A_ERRINFO, A_CFGERR, A_ID = 0x06, 0x0C, 0x05, 0x00
A_CLKSEL, A_PRESCALE, A_ATB1, A_CLKOBS, A_DBGOBS = 0x42, 0x69, 0x4A, 0x4C, 0x4D
A_ISLAND_PWR = 0x40
A_WRXLOOP, A_CDRSTATE, A_OTR, A_FCB = 0xB2, 0x68, 0xE5, 0xEB
A_RXFLAGS, A_RXFLLERR = 0xF9, 0xFA
DIRECT_ADDRS = {f['chunks'][0]['addr'] for f in MAP['fields'] if f['direct']}
TRIM_ADDR = {s: FIELDS[b.TRIM_FIELD[s]]['chunks'][0]['addr'] for s in b.SAMPLERS}


KEEPER_LINE = 'XXLKP m1_910_878# m1_990_558# m1_910_878# m1_2326_878# pt_pll_ring__lock2s__p_pfet_03v3_w0p42_l4'


def write_macro(keeper, missing=False):
    """A stand-in for analog/timing/generated/pll_ring.lvs.spice: the v11 lock detector, plus the pt_lock2 HOLD keeper
    XLKP when `keeper`; `missing` names a path that does not exist."""
    f = tempfile.NamedTemporaryFile('w', suffix='.lvs.spice', delete=False)
    f.write('.subckt pt_pll_ring REF EN\nXXLU m1_14574_128538# XHF/ENB VDD VDD pt_pll_ring__p_pfet_03v3_w0p5_l5\n')
    if keeper:
        f.write(KEEPER_LINE + '\n')
    f.write('.ends pt_pll_ring\n')
    f.close()
    return Path(f.name) if not missing else Path(f.name).with_name('absent.lvs.spice')


def addr_of(name):
    return FIELDS[name]['chunks'][0]['addr']


def field_in(reg, name):
    c = FIELDS[name]['chunks'][0]
    return (reg >> c['reg_lsb']) & ((1 << c['width']) - 1)


class FakeSpi:
    """SPI mode 0 slave: one 32-clock transfer per xfer. Shadow registers, COMMIT copies shadow to active, direct (live)
    fields act on the write (register-map.md 'direct'); optional commit rejections and write rejections (no leaf).
    `on_read(addr)` lets a board answer status addresses (0xF0-0xFF)."""

    def __init__(self):
        self.shadow = {a: r['reset'] for a, r in REGS.items()}
        self.active = dict(self.shadow)
        self.log = []
        self.commits = []
        self.sclk_edges = 0
        self.info = 0
        self.cfgerr = 0
        self.reject_commits = []
        self.no_leaf = set()
        self.on_read = None

    def xfer(self, cmd, addr, data):
        self.sclk_edges += b.SCLK_PER_XFER
        self.log.append((cmd, addr, data))
        if cmd & 0x80:
            if addr == A_CFGERR:
                self.cfgerr = 0
            if addr == A_ATB1 and field_in(data, 'debug.atb.atb1') in self.no_leaf:
                self.cfgerr |= 1
                return 0
            self.shadow[addr] = data & 0xFFFF
            if addr in DIRECT_ADDRS:
                self.active[addr] = self.shadow[addr]
            if addr == A_COMMIT and data & 1:
                if self.reject_commits:
                    self.info = self.reject_commits.pop(0)
                else:
                    self.active = dict(self.shadow)
                    self.info = 0
                self.commits.append((len(self.log) - 1, dict(self.active)))
            return 0
        v = self.on_read(addr) if self.on_read else None
        if v is not None:
            return v & 0xFFFF
        if addr == A_ERRINFO:
            return self.info << 8
        if addr == A_CFGERR:
            return self.cfgerr
        return self.shadow.get(addr, 0)

    def writes(self, addr):
        return [e[2] for e in self.log if len(e) == 3 and e[0] == 0x80 and e[1] == addr]

    def reads(self, addr):
        return [i for i, e in enumerate(self.log) if len(e) == 3 and e[0] == 0x00 and e[1] == addr]

    def commits_with(self, addr):
        return [act[addr] for _, act in self.commits if addr in act]

    def active_at(self, log_index):
        """Active register set in force at a log index (the last commit strictly before it, else the reset set)."""
        done = [act for i, act in self.commits if i < log_index]
        return done[-1] if done else {a: r['reset'] for a, r in REGS.items()}


class FakeBoard:
    """Board side of the abstract interface: waits go on the same timeline as the transfers."""

    def __init__(self, spi, vdd=3.30):
        self.spi, self.vdd = spi, vdd
        self.timeline = spi.log
        self.waited_us = 0
        self.atb = {}
        self.dbg0 = 1                 # DBG_OBS0 pad level
        self.obs_hz = None
        spi.on_read = self._on_read

    def wait_us(self, t):
        self.waited_us += t
        self.timeline.append(('wait', t))
        self._tick(t)

    def _tick(self, t):
        pass

    def _on_read(self, addr):
        return None

    def dbg_obs0(self):
        return self.dbg0

    def atb_read(self, code):
        self.timeline.append(('atb_read', code))
        return self.atb.get(code)

    def clk_obs_hz(self):
        return self.obs_hz


def make(chip='wired', board_cls=FakeBoard, **kw):
    spi = FakeSpi()
    board = board_cls(spi, **kw)
    return b.GuardedRegs(spi, chip), board, spi


def islands_on(r, *names):
    """sequence.py step 5 order: the island switches are enabled in `debug.island_power` and committed first."""
    r.set(**{f'debug.island_power.{n}': 1 for n in names}); r.commit()


VREG_TX_SELECTED = (('rf', 37, ('pll', 'conv'), 'conv'), ('rf', 37, ('pll', 'conv'), 'pll'), ('wired', 6, ('pll',), 'pll'))   # chip, code, on, off


class TestCodesFromMap(unittest.TestCase):
    def test_codes_are_read_from_the_register_map(self):
        v = FIELDS['debug.clk_select.host_clk']['values']
        self.assertEqual(b.HOST_CLK_UNWIRED, (v.index('ref_in'), v.index('h2d_direct')))
        self.assertEqual(b.HOST_CLK_UNWIRED, (2, 6))
        self.assertTrue(set(b.HOST_CLK_UNWIRED).isdisjoint(FIELDS['debug.clk_select.host_clk']['allowed']))
        self.assertEqual(b.HOST_CLK_INTERNAL_PLL, v.index('internal_pll'))
        w = FIELDS['debug.clk_select.wire_line']['values']
        self.assertEqual((w.index('ref_in'), w.index('aux_clk')), (2, 3))
        self.assertEqual(b.HOST_PRESCALE_VALUES, ['stopped', 2, 4, 8, 16])
        self.assertEqual(b.B54_READS, 9)
        self.assertGreaterEqual(b.B54_READS * b.SCLK_PER_XFER, b.B54_SCLK)
        self.assertEqual((b.B54_WAIT_US, b.B54_SCLK, b.SCLK_PER_XFER), (100, 256, 32))
        self.assertEqual((b.ATB1_VREG_TX['wired'], b.ATB1_VREG_TX['rf']), (6, 37))
        self.assertEqual(b.ATB1_CONV_GATED, {'wired': (37,)})
        self.assertEqual(sorted(b.ATB1_UNBUFFERED_WIRED), [24, 41])
        self.assertEqual({isl: FIELDS[n]['chunks'][0]['reg_lsb'] for isl, n in b.ISLAND_FIELD.items()}, MAP['islands'])
        self.assertEqual((MAP['islands']['pll'], MAP['islands']['conv']), (2, 4))
        self.assertEqual(A_ISLAND_PWR, addr_of('debug.island_power.conv'))
        self.assertEqual(b.ATB1_GROUP[b.ATB1['vreg_tx']], 'pll_conv')
        self.assertEqual(b.ATB1_NEEDS_CONV, {'rf': (37,)})
        self.assertEqual(b.VREG_TX_ISLANDS, {'wired': ('pll',), 'rf': ('pll', 'conv')})
        self.assertEqual([b.atb1_islands(c, b.ATB1_VREG_TX[c]) for c in ('wired', 'rf')], [('pll',), ('pll', 'conv')])
        self.assertEqual([b.atb1_islands(c, code) for c in ('wired', 'rf') for code in b.ATB1.values() if code != b.ATB1_VREG_TX[c]], [()] * 118)
        self.assertEqual(b.CLK_OBS_CDR, FIELDS['debug.clk_obs.source']['values'].index('cdr_recovered'))
        self.assertEqual(b.CLK_OBS_CDR, 14)
        self.assertEqual((b.CLK_OBS_MIN_DIV, b.CDR_ACTIVE), (2, 2))
        self.assertEqual(b.DBG_OBS['pll_cdr_lock'], 48)
        self.assertEqual(b.DBG_OBS['bandgap_ok'], 12)
        self.assertEqual(b.FREQ_SOURCE_VALUES, ['fll_done', 'ring_lock', 'counter_lock', 'forced'])
        self.assertEqual(b.FREQ_SOURCE_DEFAULT, 'counter_lock')
        self.assertEqual(b.HANDOVER_PPM, (-3000.0, 0.0))
        self.assertEqual(b.TRIM_CODES, 1024)
        self.assertEqual(sorted(TRIM_ADDR.values()), list(range(0x8B, 0x93)))
        self.assertEqual([b.TRIM_FIELD[('d', k)] for k in range(4)], [f'slicer.offset.trim_d{k}' for k in range(4)])
        self.assertEqual([b.TRIM_FIELD[('e', k)] for k in range(4)], [f'slicer.offset.trim_e{k}' for k in range(4)])
        self.assertEqual((b.OTR_FIELD, addr_of(b.OTR_FIELD), FIELDS[b.OTR_FIELD]['bits']), ('cdr.ac3.otr', 0xE5, 6))
        self.assertEqual(b.SAMPLERS, tuple((kind, k) for kind in 'de' for k in range(4)))


class TestBiasInterlock(unittest.TestCase):
    def test_enables_wait_256_sclk_then_reference_selects(self):
        r, board, spi = make()
        out = b.bias_interlock(r, board)
        log = spi.log
        bias, bgap = addr_of('core.biasgen.ena'), addr_of('core.refchain.bgap_ena')
        first_commit = log.index((0x80, A_COMMIT, 1))
        self.assertEqual(field_in(spi.writes(bias)[0], 'core.biasgen.ena'), 1)
        self.assertEqual(field_in(spi.writes(bgap)[0], 'core.refchain.bgap_ena'), 1)
        self.assertLess(log.index((0x80, bgap, spi.writes(bgap)[0])), first_commit)
        self.assertLess(log.index((0x80, bias, spi.writes(bias)[0])), first_commit)
        waits = [i for i, e in enumerate(log) if e == ('wait', 100)]
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], first_commit)
        reads = spi.reads(A_ID)
        self.assertEqual(len(reads), 9)
        self.assertGreater(min(reads), waits[0])
        refsel = [i for i, e in enumerate(log) if len(e) == 3 and e[0] == 0x80 and e[1] == bias and field_in(e[2], 'core.biasgen.ref_sel_vbg')]
        self.assertTrue(refsel)
        self.assertGreater(min(refsel), max(reads))
        between = [e for e in log[waits[0]:min(refsel)] if e[0] == 0x00]
        self.assertEqual(len(between) * b.SCLK_PER_XFER, 288)
        self.assertGreaterEqual(len(between) * b.SCLK_PER_XFER, b.B54_SCLK)
        self.assertEqual((out['sclk'], out['wait_us'], board.waited_us), (288, 100, 100))
        self.assertEqual(field_in(spi.active[bias], 'core.biasgen.ref_sel_vbg'), 1)
        self.assertEqual(field_in(spi.active[bias], 'core.biasgen.ref_sel_coarse'), 1)
        self.assertEqual(field_in(spi.active[bias], 'core.biasgen.ena'), 1)

    def test_reuses_regs_clocks_not_a_second_implementation(self):
        r, board, spi = make()
        with patch.object(b.Regs, 'clocks', autospec=True, side_effect=b.Regs.clocks) as m:
            b.bias_interlock(r, board)
        m.assert_called_once()
        self.assertIs(m.call_args.args[0], r)
        self.assertEqual(m.call_args.args[1], b.B54_READS)

    def test_eight_reads_pass_the_boundary_seven_fail(self):
        r, board, spi = make()
        out = b.bias_interlock(r, board, reads=8)
        self.assertEqual(out['sclk'], 256)
        self.assertEqual(len(spi.reads(A_ID)), 8)
        r, board, spi = make()
        with self.assertRaises(b.InterlockError) as cm:
            b.bias_interlock(r, board, reads=7)
        self.assertIn('224 SCLK', str(cm.exception))
        self.assertEqual(spi.log, [])

    def test_short_reads_refused_before_any_spi_write(self):
        r, board, spi = make()
        for reads in (0, 1, 7):
            with self.subTest(reads=reads), self.assertRaises(b.InterlockError):
                b.bias_interlock(r, board, reads=reads)
        self.assertEqual((spi.log, spi.sclk_edges), ([], 0))

    def test_short_wait_refused_before_any_spi_write(self):
        r, board, spi = make()
        with self.assertRaises(b.InterlockError):
            b.bias_interlock(r, board, wait_us=99)
        self.assertEqual(spi.log, [])
        b.bias_interlock(r, board, wait_us=100)
        self.assertEqual(board.waited_us, 100)

    def test_longer_wait_and_reads_are_fine(self):
        r, board, spi = make()
        out = b.bias_interlock(r, board, wait_us=250, reads=12)
        self.assertEqual((out['wait_us'], out['sclk'], board.waited_us, len(spi.reads(A_ID))), (250, 384, 250, 12))

    def test_bandgap_ok_low_refused(self):
        r, board, spi = make()
        board.dbg0 = 0
        with self.assertRaises(b.InterlockError) as cm:
            b.bias_interlock(r, board)
        self.assertIn('bandgap_ok', str(cm.exception))
        sel = [field_in(d, 'debug.dbg_obs.sel0') for d in spi.writes(A_DBGOBS)]
        self.assertEqual((sel[0], sel[-1]), (12, 0))
        self.assertIn(('wait', 100), spi.log)

    def test_bandgap_ok_checked_after_the_sclk_and_select_restored(self):
        r, board, spi = make()
        r.set(**{'debug.dbg_obs.sel0': 35}); r.commit()
        start = len(spi.log)
        out = b.bias_interlock(r, board)
        self.assertEqual(out['bandgap_ok'], 1)
        self.assertEqual(field_in(spi.active[A_DBGOBS], 'debug.dbg_obs.sel0'), 35)
        sel = [i for i, e in enumerate(spi.log) if i >= start and len(e) == 3 and e[0] == 0x80 and e[1] == A_DBGOBS]
        self.assertGreater(min(sel), max(spi.reads(A_ID)))
        self.assertEqual([field_in(spi.log[i][2], 'debug.dbg_obs.sel0') for i in sel], [12, 35])

    def test_board_without_dbg_obs_skips_the_check(self):
        class WaitOnlyBoard:
            def __init__(self):
                self.waited_us = 0

            def wait_us(self, t):
                self.waited_us += t

        spi = FakeSpi()
        board = WaitOnlyBoard()
        out = b.bias_interlock(b.GuardedRegs(spi, 'wired'), board)
        self.assertIsNone(out['bandgap_ok'])
        self.assertEqual((spi.writes(A_DBGOBS), board.waited_us), ([], 100))

    def test_bgap_toggle_with_conv_active_refused(self):
        for names in (('refbuf.state.state',), ('adc_i.state.state', 'dac_q.state.state')):
            r, board, spi = make('rf')
            r.set(**{n: 2 for n in names}); r.commit()
            before = len(spi.log)
            with self.subTest(names=names), self.assertRaises(b.InterlockError) as cm:
                b.bias_interlock(r, board)
            self.assertIn('MOD-17', str(cm.exception))
            self.assertEqual(len(spi.log), before)
            self.assertEqual(spi.writes(addr_of('core.refchain.bgap_ena')), [])

    def test_bgap_already_on_with_conv_active_is_not_a_toggle(self):
        r, board, spi = make('rf')
        r.set(**{'core.refchain.bgap_ena': 1, 'dac_i.state.state': 2}); r.commit()
        b.bias_interlock(r, board)
        self.assertEqual(field_in(spi.active[addr_of('core.refchain.bgap_ena')], 'core.refchain.bgap_ena'), 1)

    def test_commit_rejection_propagates(self):
        r, board, spi = make()
        spi.reject_commits.append(0x1D)
        with self.assertRaises(CommitError):
            b.bias_interlock(r, board)
        self.assertEqual(field_in(spi.active[addr_of('core.biasgen.ena')], 'core.biasgen.ena'), 0)
        self.assertEqual(spi.reads(A_ID), [])


class TestHostClkGuard(unittest.TestCase):
    def test_unwired_codes_refused_before_any_write(self):
        r, board, spi = make()
        for code in b.HOST_CLK_UNWIRED:
            with self.subTest(code=code), self.assertRaises(b.HostClkUnwired) as cm:
                r.set(**{'debug.clk_select.host_clk': code})
            for text in ('c_clockmux_cs', 'c_cdr_fup', b.HOST_CLK_VALUES[code], 'configure_pll_free_host_clk'):
                self.assertIn(text, str(cm.exception))
        self.assertEqual((spi.log, spi.sclk_edges), ([], 0))

    def test_guard_applies_on_both_chips_and_to_a_field_batch(self):
        for chip in ('wired', 'rf'):
            r, board, spi = make(chip)
            with self.assertRaises(b.HostClkUnwired):
                r.set(**{'clockmux.config.host_prescale': 2, 'debug.clk_select.host_clk': 6})
            self.assertEqual(spi.log, [])

    def test_guard_is_a_value_error_on_a_regs(self):
        r, board, spi = make()
        self.assertIsInstance(r, Regs)
        self.assertIsInstance(r, b.GuardedRegs)
        self.assertTrue(issubclass(b.HostClkUnwired, ValueError))
        with self.assertRaises(ValueError):
            r.set(**{'debug.clk_select.host_clk': 2})

    def test_plain_regs_refuses_only_through_the_map(self):
        spi = FakeSpi()
        r = Regs(spi, 'wired')
        with self.assertRaises(ValueError):
            r.set(**{'debug.clk_select.host_clk': 2})
        self.assertEqual(spi.log, [])

    def test_other_rejected_codes_still_refused_by_the_map(self):
        r, board, spi = make()
        for code in (3, 4, 7):
            with self.subTest(code=code), self.assertRaises(ValueError):
                r.set(**{'debug.clk_select.host_clk': code})
        self.assertEqual(spi.log, [])

    def test_allowed_codes_pass(self):
        r, board, spi = make()
        for code in (0, 1, 5):
            r.set(**{'debug.clk_select.host_clk': code}); r.commit()
            self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.host_clk'), code)

    def test_configure_pll_free_ref_in_from_reset(self):
        r, board, spi = make()
        out = b.configure_pll_free_host_clk(r, 'ref_in', 4, source_hz=100e6)
        self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.wire_line'), 2)
        self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.host_clk'), 1)
        self.assertEqual(field_in(spi.active[A_PRESCALE], 'clockmux.config.host_prescale'), 2)
        self.assertEqual((out['source'], out['prescale'], out['host_clk_hz']), ('ref_in', 4, 25e6))
        for reg in spi.commits_with(A_CLKSEL):
            self.assertNotIn(field_in(reg, 'debug.clk_select.host_clk'), b.HOST_CLK_UNWIRED)
        for d in spi.writes(A_CLKSEL):
            self.assertNotIn(field_in(d, 'debug.clk_select.host_clk'), b.HOST_CLK_UNWIRED)
        self.assertEqual(len(spi.commits), 1)

    def test_configure_pll_free_aux_clk(self):
        r, board, spi = make()
        out = b.configure_pll_free_host_clk(r, 'aux_clk', 16)
        self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.wire_line'), 3)
        self.assertEqual(field_in(spi.active[A_PRESCALE], 'clockmux.config.host_prescale'), 4)
        self.assertIsNone(out['host_clk_hz'])

    def test_break_before_make_through_zero_codes(self):
        r, board, spi = make()
        b.configure_pll_free_host_clk(r, 'aux_clk', 16)
        spi.commits.clear()
        b.configure_pll_free_host_clk(r, 'ref_in', 2)
        sel = [(field_in(x, 'debug.clk_select.wire_line'), field_in(x, 'debug.clk_select.host_clk')) for x in spi.commits_with(A_CLKSEL)]
        pre = [field_in(x, 'clockmux.config.host_prescale') for x in spi.commits_with(A_PRESCALE)]
        self.assertEqual(sel, [(0, 1), (2, 1)])
        self.assertEqual(pre, [0, 1])
        self.assertEqual(len(spi.commits), 2)
        self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.wire_line'), 2)
        self.assertEqual(field_in(spi.active[A_PRESCALE], 'clockmux.config.host_prescale'), 1)

    def test_host_clk_host_follow_goes_through_stopped(self):
        r, board, spi = make()
        r.set(**{'debug.clk_select.host_clk': 5, 'ring_c.config.line_pll': 1}); r.commit()
        spi.commits.clear()
        b.configure_pll_free_host_clk(r, 'ref_in', 8)
        self.assertEqual([field_in(x, 'debug.clk_select.host_clk') for x in spi.commits_with(A_CLKSEL)], [0, 1])

    def test_same_targets_no_extra_commits(self):
        r, board, spi = make()
        b.configure_pll_free_host_clk(r, 'ref_in', 4)
        spi.commits.clear()
        b.configure_pll_free_host_clk(r, 'ref_in', 4)
        self.assertEqual(len(spi.commits), 1)
        self.assertEqual([field_in(x, 'debug.clk_select.wire_line') for x in spi.commits_with(A_CLKSEL)], [2])

    def test_bad_arguments(self):
        r, board, spi = make()
        for src, pre in (('h2d', 4), ('ref_in', 3), ('wclk_in', 4), ('ref_in', 0)):
            with self.subTest(src=src, pre=pre), self.assertRaises(ValueError):
                b.configure_pll_free_host_clk(r, src, pre)
        self.assertEqual(spi.log, [])

    def test_commit_rejection_propagates(self):
        r, board, spi = make()
        spi.reject_commits.append(0x2B)
        with self.assertRaises(CommitError):
            b.configure_pll_free_host_clk(r, 'aux_clk', 4)
        self.assertEqual(field_in(spi.active[A_CLKSEL], 'debug.clk_select.wire_line'), 0)


class TestAtb1(unittest.TestCase):
    def test_vreg_tx_on_wired_routes_to_code_6(self):
        r, board, spi = make('wired')
        islands_on(r, 'pll')
        powered = len(spi.commits)
        board.atb[6] = 2.48
        self.assertEqual(b.read_vreg_tx(r, board), 2.48)
        self.assertEqual([field_in(d, 'debug.atb.atb1') for d in spi.writes(A_ATB1)], [6, 0])
        self.assertEqual([field_in(act[A_ATB1], 'debug.atb.atb1') for _, act in spi.commits[powered:]], [6, 0])
        self.assertEqual(field_in(spi.active_at(spi.log.index(('atb_read', 6)))[A_ATB1], 'debug.atb.atb1'), 6)
        self.assertEqual(field_in(spi.active_at(spi.log.index(('atb_read', 6)))[A_ISLAND_PWR], 'debug.island_power.pll'), 1)

    def test_vreg_tx_on_rf_is_code_37(self):
        r, board, spi = make('rf')
        islands_on(r, 'pll', 'conv')
        board.atb[37] = 1.9
        self.assertEqual(b.read_vreg_tx(r, board), 1.9)
        self.assertEqual([field_in(d, 'debug.atb.atb1') for d in spi.writes(A_ATB1)], [37, 0])
        self.assertEqual(field_in(spi.active_at(spi.log.index(('atb_read', 37)))[A_ISLAND_PWR], 'debug.island_power.conv'), 1)

    def test_code_37_refused_on_wired_before_any_write(self):
        r, board, spi = make('wired')
        with self.assertRaises(b.Atb1Refused) as cm:
            b.select_atb1(r, 37)
        self.assertIn('conv', str(cm.exception))
        self.assertIn('code 6', str(cm.exception))
        self.assertEqual(spi.writes(A_ATB1), [])
        with self.assertRaises(b.Atb1Refused):
            r.set(**{'debug.atb.atb1': 37})
        self.assertEqual(spi.log, [])

    def test_rf_code_37_refused_while_conv_is_off_even_with_pll_on(self):
        for islands in ((), ('pll',)):
            r, board, spi = make('rf')
            islands_on(r, *islands)
            before = len(spi.log)
            for select in (lambda: b.select_atb1(r, 37), lambda: r.set(**{'debug.atb.atb1': 37})):
                with self.subTest(islands=islands), self.assertRaises(b.Atb1Refused) as cm:
                    select()
                for text in ('code 37', 'pll_conv', 'conv island', 'BUG-3', 'INT-04 F3', f'{b.ISLAND_FIELD["conv"]} = 0'):
                    self.assertIn(text, str(cm.exception))
            with self.subTest(islands=islands), self.assertRaises(b.Atb1Refused) as cm:
                b.read_vreg_tx(r, board)
            self.assertIn(f'{b.ISLAND_FIELD["conv"]} = 0', str(cm.exception))
            self.assertEqual((spi.writes(A_ATB1), spi.log[before:]), ([], []))

    def test_vreg_tx_refused_while_pll_is_off(self):
        for chip, islands in (('rf', ('conv',)), ('wired', ())):
            r, board, spi = make(chip)
            islands_on(r, *islands)
            before = len(spi.log)
            with self.subTest(chip=chip), self.assertRaises(b.Atb1Refused) as cm:
                b.read_vreg_tx(r, board)
            self.assertIn('RAIL_pll', str(cm.exception))
            self.assertIn(f'{b.ISLAND_FIELD["pll"]} = 0', str(cm.exception))
            self.assertNotIn(f'{b.ISLAND_FIELD["conv"]} = 0', str(cm.exception))
            self.assertEqual((spi.writes(A_ATB1), spi.log[before:]), ([], []))

    def test_island_enabled_in_the_same_set_as_the_code_is_not_on_yet(self):
        r, board, spi = make('rf')
        with self.assertRaises(b.Atb1Refused):
            r.set(**{'debug.island_power.conv': 1, 'debug.island_power.pll': 1, 'debug.atb.atb1': 37})
        self.assertEqual(spi.log, [])
        self.assertEqual((r.get('debug.island_power.conv'), r.get('debug.island_power.pll')), (0, 0))

    def test_rf_code_37_refused_when_same_set_turns_conv_off(self):
        for conv in (0, 2):  # Both values store 0 in the one-bit field.
            with self.subTest(conv=conv):
                r, board, spi = make('rf')
                islands_on(r, 'pll', 'conv')
                host_shadow, spi_shadow = dict(r.shadow), dict(spi.shadow)
                before = len(spi.log)
                with self.assertRaisesRegex(b.Atb1Refused, r'debug\.island_power\.conv = 0'):
                    r.set(**{'debug.island_power.conv': conv, 'debug.atb.atb1': 37})
                self.assertEqual(spi.log[before:], [])
                self.assertEqual(r.shadow, host_shadow)
                self.assertEqual(spi.shadow, spi_shadow)

    def test_vreg_tx_commits_pending_pll_before_sampling_preselected_code(self):
        for chip, code in (('wired', 6), ('rf', 37)):
            with self.subTest(chip=chip):
                r, board, spi = make(chip)
                if chip == 'rf':
                    islands_on(r, 'conv')
                b.select_atb1(r, code)
                r.set(**{'debug.island_power.pll': 1})
                self.assertEqual(field_in(spi.active[A_ISLAND_PWR], 'debug.island_power.pll'), 0)
                board.atb[code] = 2.48
                self.assertEqual(b.read_vreg_tx(r, board), 2.48)
                sampled = spi.active_at(spi.log.index(('atb_read', code)))
                self.assertEqual(field_in(sampled[A_ATB1], 'debug.atb.atb1'), code)
                self.assertEqual(field_in(sampled[A_ISLAND_PWR], 'debug.island_power.pll'), 1)
                if chip == 'rf':
                    self.assertEqual(field_in(sampled[A_ISLAND_PWR], 'debug.island_power.conv'), 1)

    def test_standalone_island_off_refused_while_vreg_tx_is_selected(self):
        for chip, code, islands, off in VREG_TX_SELECTED:
            for value in (0, 2):  # Both values store 0 in the one-bit field.
                with self.subTest(chip=chip, off=off, value=value):
                    r, board, spi = make(chip)
                    islands_on(r, *islands)
                    b.select_atb1(r, code)
                    host_shadow, spi_shadow = dict(r.shadow), dict(spi.shadow)
                    before = len(spi.log)
                    with self.assertRaisesRegex(b.Atb1Refused, rf'debug\.island_power\.{off} = 0') as cm:
                        r.set(**{f'debug.island_power.{off}': value})
                    self.assertIn('deselect_atb1', str(cm.exception))
                    self.assertEqual(spi.log[before:], [])
                    self.assertEqual(r.shadow, host_shadow)
                    self.assertEqual(spi.shadow, spi_shadow)

    def test_both_islands_off_in_one_set_refused_on_rf(self):
        r, board, spi = make('rf')
        islands_on(r, 'pll', 'conv')
        b.select_atb1(r, 37)
        before = len(spi.log)
        with self.assertRaises(b.Atb1Refused) as cm:
            r.set(**{'debug.island_power.pll': 0, 'debug.island_power.conv': 0})
        for isl in ('pll', 'conv'):
            self.assertIn(f'{b.ISLAND_FIELD[isl]} = 0', str(cm.exception))
        self.assertEqual(spi.log[before:], [])

    def test_rejected_atb_word_preserves_vreg_tx_and_blocks_island_off(self):
        for chip, code, islands, off in VREG_TX_SELECTED:
            island = b.ISLAND_FIELD[off]
            missing_atb0, missing_atb1 = (22, 7) if chip == 'rf' else (14, 8)
            for atb in ({'debug.atb.atb1': missing_atb1}, {'debug.atb.atb0': missing_atb0},
                        {'debug.atb.atb1': 0, 'debug.atb.atb0': missing_atb0}):
                for same_set in (False, True):
                    with self.subTest(chip=chip, island=off, atb=atb, same_set=same_set):
                        r, _, spi = make(chip)
                        islands_on(r, *islands)
                        b.select_atb1(r, code)
                        host_shadow, spi_shadow = dict(r.shadow), dict(spi.shadow)
                        before = len(spi.log)
                        updates = dict(atb)
                        if same_set:
                            updates[island] = 0
                        with self.assertRaises(b.Atb1Refused):
                            r.set(**updates)
                        with self.assertRaises(b.Atb1Refused):
                            r.set(**{island: 0})
                        self.assertEqual(spi.log[before:], [])
                        self.assertEqual(r.shadow, host_shadow)
                        self.assertEqual(spi.shadow, spi_shadow)

    def test_failed_field_validation_preserves_pending_selection(self):
        for chip, code, islands, off in VREG_TX_SELECTED:
            for invalid in ({'debug.atb.atb0': 4}, {'cdr.state.state': 3}):
                with self.subTest(chip=chip, island=off, invalid=invalid):
                    r, _, spi = make(chip)
                    islands_on(r, *islands)
                    r.set(**{'debug.atb.atb1': code})  # pending in the chip shadow
                    host_shadow, spi_shadow = dict(r.shadow), dict(spi.shadow)
                    before = len(spi.log)
                    with self.assertRaises(ValueError):
                        r.set(**{'debug.atb.atb1': 0, **invalid})
                    with self.assertRaises(b.Atb1Refused):
                        r.set(**{b.ISLAND_FIELD[off]: 0})
                    self.assertEqual(spi.log[before:], [])
                    self.assertEqual(r.shadow, host_shadow)
                    self.assertEqual(spi.shadow, spi_shadow)

    def test_select_rejects_missing_leaf_before_break_before_make(self):
        for chip, missing in (('rf', 7), ('wired', 8)):
            with self.subTest(chip=chip):
                r, _, spi = make(chip)
                b.select_atb1(r, 9)
                before = len(spi.log)
                with self.assertRaises(b.Atb1Refused):
                    b.select_atb1(r, missing)
                self.assertEqual(spi.log[before:], [])
                self.assertEqual(r.get(b.ATB1_FIELD), 9)

    def test_deselect_preserves_a_valid_atb0_selection(self):
        for chip, atb0 in (('rf', 14), ('wired', 22)):
            with self.subTest(chip=chip):
                r, _, spi = make(chip)
                islands_on(r, *b.VREG_TX_ISLANDS[chip])
                r.set(**{b.ATB0_FIELD: atb0, b.ATB1_FIELD: b.ATB1_VREG_TX[chip]})
                r.commit()
                r.set(**{b.ATB1_FIELD: 0, b.ISLAND_FIELD['pll']: 0})
                r.commit()
                word = spi.active[A_ATB1]
                self.assertEqual((field_in(word, b.ATB0_FIELD), field_in(word, b.ATB1_FIELD)), (atb0, 0))
                self.assertEqual(field_in(spi.active[A_ISLAND_PWR], b.ISLAND_FIELD['pll']), 0)

    def test_island_off_in_the_same_set_as_a_vreg_tx_select_is_refused(self):
        for chip, code, islands, off in (('rf', 37, ('pll', 'conv'), 'pll'), ('wired', 6, ('pll',), 'pll')):
            with self.subTest(chip=chip):
                r, board, spi = make(chip)
                islands_on(r, *islands)
                host_shadow, spi_shadow = dict(r.shadow), dict(spi.shadow)
                before = len(spi.log)
                with self.assertRaisesRegex(b.Atb1Refused, rf'debug\.island_power\.{off} = 0'):
                    r.set(**{'debug.atb.atb1': code, f'debug.island_power.{off}': 0})
                self.assertEqual(spi.log[before:], [])
                self.assertEqual(r.shadow, host_shadow)
                self.assertEqual(spi.shadow, spi_shadow)

    def test_deselect_then_island_off_is_still_accepted(self):
        for chip, code, islands, off in VREG_TX_SELECTED:
            with self.subTest(chip=chip, off=off):
                r, board, spi = make(chip)
                islands_on(r, *islands)
                b.select_atb1(r, code)
                r.set(**{'debug.island_power.debug': 1}); r.commit()        # another island: not refused
                b.deselect_atb1(r)
                r.set(**{f'debug.island_power.{off}': 0}); r.commit()
                self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 0)
                self.assertEqual(field_in(spi.active[A_ISLAND_PWR], f'debug.island_power.{off}'), 0)

    def test_island_off_in_the_same_set_as_the_deselect_is_accepted(self):
        for chip, code, islands, off in VREG_TX_SELECTED:
            with self.subTest(chip=chip, off=off):
                r, board, spi = make(chip)
                islands_on(r, *islands)
                b.select_atb1(r, code)
                spi.commits.clear()
                r.set(**{'debug.atb.atb1': 0, f'debug.island_power.{off}': 0}); r.commit()     # two shadow registers, one COMMIT
                self.assertEqual(len(spi.commits), 1)
                active = spi.commits[0][1]
                self.assertEqual(field_in(active[A_ATB1], 'debug.atb.atb1'), 0)
                self.assertEqual(field_in(active[A_ISLAND_PWR], f'debug.island_power.{off}'), 0)

    def test_only_an_island_that_is_on_is_protected(self):
        for chip, code, on in (('rf', 37, ('conv',)), ('wired', 6, ())):
            with self.subTest(chip=chip):
                r, board, spi = make(chip)
                islands_on(r, *on)
                r.set(**{'debug.atb.atb1': code, 'debug.island_power.pll': 0})     # pll is already off: nothing switches off
                self.assertEqual((r.get('debug.atb.atb1'), r.get('debug.island_power.pll')), (code, 0))
                r.set(**{'debug.island_power.pll': 1}); r.commit()                 # and it can still be enabled
                self.assertEqual(field_in(spi.active[A_ISLAND_PWR], 'debug.island_power.pll'), 1)

    def test_island_rule_covers_the_vreg_tx_leaves_only(self):
        for chip, code, island in (('rf', 16, 'rf'), ('wired', 24, 'wired')):
            with self.subTest(chip=chip):
                r, board, spi = make(chip)
                islands_on(r, island)
                b.select_atb1(r, code)
                r.set(**{f'debug.island_power.{island}': 0}); r.commit()           # not a VREG_TX leaf: left to the caller
                self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), code)
                self.assertEqual(field_in(spi.active[A_ISLAND_PWR], f'debug.island_power.{island}'), 0)

    def test_island_check_reads_the_host_shadow(self):
        r, board, spi = make('rf')
        r.set(**{'debug.island_power.pll': 1, 'debug.island_power.conv': 1})       # in the shadow, not committed
        self.assertEqual(field_in(spi.active[A_ISLAND_PWR], 'debug.island_power.conv'), 0)
        self.assertEqual(b.select_atb1(r, 37), 37)
        bits = ('debug.island_power.pll', 'debug.island_power.conv')
        self.assertEqual([field_in(act[A_ISLAND_PWR], i) for _, act in spi.commits for i in bits], [1, 1])
        self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 37)

    def test_code_37_allowed_on_rf(self):
        r, board, spi = make('rf')
        islands_on(r, 'conv')
        self.assertEqual(b.select_atb1(r, 37), 37)
        self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 37)

    def test_conv_rule_touches_no_other_code(self):
        for chip in ('wired', 'rf'):
            r, board, spi = make(chip)
            self.assertEqual(b.select_atb1(r, 6), 6)
            b.deselect_atb1(r)
            self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 0)

    def test_unbuffered_codes_refused_while_cdr_active(self):
        r, board, spi = make('wired')
        r.set(**{'cdr.state.state': 2}); r.commit()
        for code in b.ATB1_UNBUFFERED_WIRED:
            with self.subTest(code=code), self.assertRaises(b.Atb1Refused) as cm:
                b.select_atb1(r, code)
            self.assertIn('DBG-04', str(cm.exception))
            with self.assertRaises(b.Atb1Refused):
                r.set(**{'debug.atb.atb1': code})
        self.assertEqual(spi.writes(A_ATB1), [])

    def test_unbuffered_codes_allowed_while_cdr_not_active(self):
        for state in (0, 1):
            r, board, spi = make('wired')
            r.set(**{'cdr.state.state': state}); r.commit()
            self.assertEqual(b.select_atb1(r, 41), 41)
            self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 41)
            self.assertEqual(b.select_atb1(r, 24), 24)

    def test_unbuffered_guard_is_wired_only(self):
        r, board, spi = make('rf')
        r.set(**{'cdr.state.state': 2}); r.commit()
        self.assertEqual(b.select_atb1(r, 41), 41)

    def test_break_before_make_between_codes(self):
        r, board, spi = make('wired')
        b.select_atb1(r, 6)
        b.select_atb1(r, 9)
        self.assertEqual([field_in(x, 'debug.atb.atb1') for x in spi.commits_with(A_ATB1)], [6, 0, 9])
        b.select_atb1(r, 9)
        self.assertEqual(len(spi.commits_with(A_ATB1)), 3)
        b.deselect_atb1(r)
        self.assertEqual([field_in(x, 'debug.atb.atb1') for x in spi.commits_with(A_ATB1)][-1], 0)
        b.deselect_atb1(r)
        self.assertEqual(len(spi.commits_with(A_ATB1)), 4)

    def test_no_leaf_write_rejected_by_the_register_file(self):
        r, board, spi = make('wired')
        spi.no_leaf.add(41)
        with self.assertRaises(b.Atb1Rejected) as cm:
            b.select_atb1(r, 41)
        self.assertIn('no leaf', str(cm.exception))
        self.assertEqual(field_in(spi.shadow[A_ATB1], 'debug.atb.atb1'), 0)
        self.assertEqual(field_in(spi.active[A_ATB1], 'debug.atb.atb1'), 0)
        self.assertEqual(spi.cfgerr, 0)


class TestClkObs(unittest.TestCase):
    def test_divider_below_2_refused_before_any_write(self):
        r, board, spi = make()
        for div in (0, 1):
            with self.subTest(div=div), self.assertRaises(b.ClkObsRefused) as cm:
                r.set(**{'debug.clk_obs.divider_log2': div})
            self.assertIn('INT-04', str(cm.exception))
        with self.assertRaises(b.ClkObsRefused):
            b.select_clk_obs(r, 14, 1)
        self.assertEqual(spi.log, [])

    def test_source_alone_refused_while_divider_is_below_2(self):
        r, board, spi = make()
        with self.assertRaises(b.ClkObsRefused):
            r.set(**{'debug.clk_obs.source': 14})
        self.assertEqual(spi.log, [])
        r.set(**{'debug.clk_obs.source': 0})                       # off is always allowed
        r.set(**{'debug.clk_obs.divider_log2': 2}); r.set(**{'debug.clk_obs.source': 14})   # divider in place first

    def test_select_14_commits_off_between_sources(self):
        r, board, spi = make()
        b.select_clk_obs(r, 10)
        b.select_clk_obs(r, 14)
        self.assertEqual([field_in(x, 'debug.clk_obs.source') for x in spi.commits_with(A_CLKOBS)], [10, 0, 14])
        self.assertEqual({field_in(x, 'debug.clk_obs.divider_log2') for x in spi.commits_with(A_CLKOBS)}, {2})
        self.assertEqual(field_in(spi.active[A_CLKOBS], 'debug.clk_obs.source'), 14)

    def test_same_source_keeps_running(self):
        r, board, spi = make()
        b.select_clk_obs(r, 14, 2)
        spi.commits.clear()
        b.select_clk_obs(r, 14, 3)
        self.assertEqual([field_in(x, 'debug.clk_obs.source') for x in spi.commits_with(A_CLKOBS)], [14])
        self.assertEqual(field_in(spi.active[A_CLKOBS], 'debug.clk_obs.divider_log2'), 3)

    def test_divider_set_before_the_source_appears(self):
        r, board, spi = make()
        b.select_clk_obs(r, 10, 3)
        b.select_clk_obs(r, 14, 2)
        regs = spi.commits_with(A_CLKOBS)
        self.assertEqual([(field_in(x, 'debug.clk_obs.source'), field_in(x, 'debug.clk_obs.divider_log2')) for x in regs], [(10, 3), (0, 2), (14, 2)])

    def test_observe_cdr_v11_measures_frequency_not_lock(self):
        r, board, spi = make()
        board.obs_hz, board.dbg0 = 156.25e6, 0
        out = b.observe_cdr_lock(r, board, 'v11', expect_hz=625e6)
        self.assertEqual((out['hz'], out['lock_level'], out['divider_log2']), (625e6, 0, 2))
        self.assertTrue(out['ok'])
        self.assertEqual(field_in(spi.active[A_CLKOBS], 'debug.clk_obs.source'), 14)
        self.assertEqual(field_in(spi.writes(A_DBGOBS)[0], 'debug.dbg_obs.sel0'), 48)
        self.assertEqual(field_in(spi.active[A_DBGOBS], 'debug.dbg_obs.sel0'), 0)

    def test_observe_cdr_v12_gates_on_dbg_obs_48_only_with_keeper(self):
        r, board, spi = make()
        board.obs_hz, board.dbg0 = 156.25e6, 0
        with patch.object(b, 'RING_MACRO_LVS', write_macro(keeper=False)):
            # v11 lock detector in the macro: LOCK is not sustained, so DBG_OBS 48 is recorded and never gates
            out = b.observe_cdr_lock(r, board, 'v12', expect_hz=625e6)
            self.assertEqual((out['lock_level'], out['ok']), (0, True))
        with patch.object(b, 'RING_MACRO_LVS', write_macro(keeper=True)):
            board.dbg0 = 1
            out = b.observe_cdr_lock(r, board, 'v12', expect_hz=625e6)
            self.assertEqual((out['lock_level'], out['ok']), (1, True))
            board.dbg0 = 0
            self.assertFalse(b.observe_cdr_lock(r, board, 'v12', expect_hz=625e6)['ok'])

    def test_observe_cdr_wrong_frequency_raises(self):
        r, board, spi = make()
        board.obs_hz = 150e6
        with self.assertRaises(b.CdrLockError):
            b.observe_cdr_lock(r, board, 'v11', expect_hz=625e6)
        with self.assertRaises(ValueError):
            b.observe_cdr_lock(r, board, 'v10')
        with self.assertRaises(ValueError):
            b.select_clk_obs(r, 18)


class TestCdrLockSource(unittest.TestCase):
    def test_v11_defaults_to_counter_lock(self):
        r, board, spi = make()
        out = b.cdr_lock_source(r, 'v11')
        self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), 2)
        self.assertEqual((out['freq_source'], out['freq_source_name']), (2, 'counter_lock'))
        self.assertEqual(b.lock_source_code('v12'), 2)

    def test_v11_ring_lock_refused_before_any_write(self):
        r, board, spi = make()
        with self.assertRaises(b.LockSourceRefused) as cm:
            b.cdr_lock_source(r, 'v11', 'ring_lock')
        self.assertIn('v11-status', str(cm.exception))
        self.assertEqual(spi.log, [])
        with self.assertRaises(b.LockSourceRefused):
            b.lock_source_code('v11', 1)

    def test_v12_ring_lock_refused_while_published_macro_lacks_keeper(self):
        # The staged v12 ECO (scratch/v12/ring) is not published: with the v11 lock detector in the macro, LOCK is not
        # sustained on any revision, so ring_lock is refused before the first write; the other sources are unaffected.
        r, board, spi = make()
        with patch.object(b, 'RING_MACRO_LVS', write_macro(keeper=False)):
            self.assertFalse(b.published_ring_has_hold_keeper())
            with self.assertRaises(b.LockSourceRefused) as cm:
                b.cdr_lock_source(r, 'v12', 'ring_lock')
            self.assertIn('XLKP', str(cm.exception))
            self.assertEqual(spi.log, [])
            b.cdr_lock_source(r, 'v12', 'forced')
            self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), 3)
            b.cdr_lock_source(r, 'v12')
            self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), 2)

    def test_v12_ring_lock_supported_once_published_macro_carries_keeper(self):
        macro = write_macro(keeper=False)
        with patch.object(b, 'RING_MACRO_LVS', macro):
            with self.assertRaises(b.LockSourceRefused):              # negative control: v11 detector only
                b.lock_source_code('v12', 'ring_lock')
            macro.write_text(macro.read_text() + 'XXLKP m1_910_878# m1_990_558# VDD VDD pfet_03v3\n')
            self.assertTrue(b.published_ring_has_hold_keeper())
            r, board, spi = make()
            out = b.cdr_lock_source(r, 'v12', 'ring_lock')
            self.assertEqual((field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), out['freq_source_name']), (1, 'ring_lock'))
            with self.assertRaises(b.LockSourceRefused):              # v11 stays refused whatever the macro says
                b.lock_source_code('v11', 'ring_lock')
        with patch.object(b, 'RING_MACRO_LVS', write_macro(keeper=False, missing=True)):
            self.assertFalse(b.published_ring_has_hold_keeper())      # no macro file: no claim, refused

    def test_v11_fll_done_and_forced_allowed(self):
        r, board, spi = make()
        b.cdr_lock_source(r, 'v11', 'fll_done')
        self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), 0)
        b.cdr_lock_source(r, 'v11', 3)
        self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.freq_source'), 3)

    def test_bad_revision_or_source(self):
        r, board, spi = make()
        for rev, src in (('v10', None), ('v11', 'bogus'), ('v12', 9), ('V11', None)):
            with self.subTest(rev=rev, src=src), self.assertRaises(ValueError):
                b.cdr_lock_source(r, rev, src)
        self.assertEqual(spi.log, [])

    def test_written_while_cdr_stopped_and_restored(self):
        r, board, spi = make()
        r.set(**{'cdr.state.state': 2}); r.commit()
        spi.commits.clear()
        restart_before = r.get('wrx.loop.restart')
        out = b.cdr_lock_source(r, 'v11')
        states = [act[A_CDRSTATE] for _, act in spi.commits]
        self.assertEqual((states[0], states[-1]), (0, 2))
        self.assertEqual(len(states), 4)
        write = [i for i, e in enumerate(spi.log) if len(e) == 3 and e[0] == 0x80 and e[1] == A_WRXLOOP and field_in(e[2], 'wrx.loop.freq_source') == 2]
        self.assertEqual(len(write), 2)                        # the freq_source write, then the restart toggle of the same register
        self.assertEqual(spi.active_at(write[0])[A_CDRSTATE], 0)
        self.assertEqual(field_in(spi.active_at(write[0])[A_WRXLOOP], 'wrx.loop.freq_source'), 0)
        self.assertEqual(spi.active_at(write[1])[A_CDRSTATE], 2)
        self.assertEqual((r.get('wrx.loop.restart'), field_in(spi.active[A_WRXLOOP], 'wrx.loop.restart')), (1 - restart_before,) * 2)
        self.assertEqual(out['cdr_state'], 2)

    def test_cdr_left_off_when_it_was_off(self):
        r, board, spi = make()
        b.cdr_lock_source(r, 'v11')
        self.assertTrue(all(act[A_CDRSTATE] == 0 for _, act in spi.commits))
        self.assertEqual(len(spi.commits), 2)

    def test_rf_refused_for_the_register_part(self):
        r, board, spi = make('rf')
        with self.assertRaises(ValueError):
            b.cdr_lock_source(r, 'v11')
        self.assertEqual(spi.log, [])


class SamplerBoard(FakeBoard):
    """Threshold model of a sampler at the quiet CTLE common mode: density of 1s = sigmoid of the net offset (intrinsic
    + (code - 512) x 0.15 mV, 2 mV softness); the E samplers read the opposite polarity so a search must not assume a
    direction. Binomial-like sampling noise comes from a seeded generator."""
    MV_PER_CODE = 0.15
    MID = 512
    TAU = 2.0

    def __init__(self, spi, offsets, seed=7, deaf=False):
        super().__init__(spi)
        self.offsets, self.rng, self.deaf = offsets, random.Random(seed), deaf

    def code(self, s):
        return self.spi.active[TRIM_ADDR[s]] & 0x3FF

    def expected_code(self, s):
        return self.MID - self.offsets[s] / self.MV_PER_CODE

    def slicer_density(self, kind, k, samples):
        s = (kind, k)
        self.timeline.append(('measure', s, samples))
        if self.deaf:
            return 0.5
        net = self.offsets[s] + (self.code(s) - self.MID) * self.MV_PER_CODE
        p = 1.0 / (1.0 + math.exp(net / self.TAU))
        return sum(self.rng.random() < (1.0 - p if kind == 'e' else p) for _ in range(samples)) / samples


def issue_offsets(d=-36.0, e=-66.0, spread=3.0):
    return {('d', k): d + spread * (k - 1.5) / 1.5 for k in range(4)} | {('e', k): e + spread * (k - 1.5) / 1.5 for k in range(4)}


def sampler_setup(chip='wired', offsets=None, **kw):
    return make(chip, SamplerBoard, offsets=issue_offsets() if offsets is None else offsets, **kw)


class TestSamplerCalibration(unittest.TestCase):
    def test_eight_samplers_converge_independently(self):
        r, board, spi = sampler_setup()
        res = b.calibrate_samplers(r, board)
        self.assertEqual(set(res), set(b.SAMPLERS))
        for s, x in res.items():
            self.assertLessEqual(abs(x['code'] - board.expected_code(s)), 3, s)
            self.assertLessEqual(abs(x['density'] - 0.5), 0.1, s)
            self.assertEqual((x['kind'], x['k'], x['field']), (s[0], s[1], b.TRIM_FIELD[s]))
            self.assertEqual(spi.active[TRIM_ADDR[s]] & 0x3FF, x['code'], s)
        d = [res[('d', k)]['code'] for k in range(4)]
        e = [res[('e', k)]['code'] for k in range(4)]
        self.assertAlmostEqual(sum(d) / 4, 752, delta=3)
        self.assertAlmostEqual(sum(e) / 4, 952, delta=3)
        self.assertGreater(min(e) - max(d), 150)
        self.assertEqual(len(set(d) | set(e)), 8)

    def test_only_the_eight_trim_registers_are_written(self):
        r, board, spi = sampler_setup()
        b.calibrate_samplers(r, board)
        written = {e[1] for e in spi.log if len(e) == 3 and e[0] == 0x80}
        self.assertEqual(sorted(written), list(range(0x8B, 0x93)))
        self.assertEqual(spi.commits, [])

    def test_uniform_data_code_fails_the_edge_samplers(self):
        r, board, spi = sampler_setup()
        res = b.calibrate_samplers(r, board)
        for k in range(4):
            r.set(**{b.TRIM_FIELD[('e', k)]: res[('d', k)]['code']})
        for k in range(4):
            self.assertGreater(abs(board.slicer_density('e', k, 4096) - 0.5), 0.25)

    def test_reset_code_fails_every_sampler(self):
        r, board, spi = sampler_setup()
        for s in b.SAMPLERS:
            self.assertGreater(abs(board.slicer_density(*s, 4096) - 0.5), 0.2, s)

    def test_trim_writes_are_direct_no_commit_needed(self):
        r, board, spi = sampler_setup()
        r.set(**{b.TRIM_FIELD[('d', 0)]: 700})
        self.assertEqual(spi.active[TRIM_ADDR[('d', 0)]], 700)
        self.assertEqual(spi.commits, [])

    def test_two_phases_binary_then_linear(self):
        r, board, spi = sampler_setup(offsets={s: -36.0 for s in b.SAMPLERS})
        res = b.calibrate_samplers(r, board, samplers=(('d', 0),))
        x = res[('d', 0)]
        self.assertEqual(x['bracket'][1] - x['bracket'][0], 1)
        self.assertTrue(9 <= x['phase1_measures'] <= 12)
        self.assertEqual(x['phase2_measures'], 10)
        self.assertEqual(x['phase'], 'linear')
        self.assertLessEqual(abs(x['code'] - 752), 2)
        self.assertLess(x['slope'], 0)
        meas = [e for e in spi.log if e[0] == 'measure']
        self.assertEqual([e[2] for e in meas], [256] * x['phase1_measures'] + [4096] * 10)
        fine = [field_in(e[2], b.TRIM_FIELD[('d', 0)]) for e in spi.log if len(e) == 3 and e[0] == 0x80 and e[1] == TRIM_ADDR[('d', 0)]][x['phase1_measures']:]
        centre = sum(x['bracket']) // 2
        self.assertEqual(fine[:9], list(range(centre - 4, centre + 5)))
        self.assertEqual(fine[9], x['code'])
        self.assertLessEqual(abs(centre - 752), 2)

    def test_direction_agnostic(self):
        r, board, spi = sampler_setup(offsets={s: 40.0 for s in b.SAMPLERS})
        res = b.calibrate_samplers(r, board, samplers=(('d', 1), ('e', 1)))
        for s, x in res.items():
            self.assertLessEqual(abs(x['code'] - board.expected_code(s)), 3, s)
            self.assertLessEqual(abs(x['density'] - 0.5), 0.1, s)
        self.assertLess(res[('d', 1)]['slope'], 0)
        self.assertGreater(res[('e', 1)]['slope'], 0)

    def test_positive_offsets(self):
        r, board, spi = sampler_setup(offsets={s: +50.0 for s in b.SAMPLERS})
        res = b.calibrate_samplers(r, board, samplers=(('d', 2), ('e', 3)))
        for s, x in res.items():
            self.assertLessEqual(abs(x['code'] - board.expected_code(s)), 3, s)

    def test_offset_outside_the_trim_range_raises(self):
        r, board, spi = sampler_setup(offsets={('e', 0): -120.0, ('d', 0): 0.0})
        with self.assertRaises(b.CalibrationError) as cm:
            b.calibrate_samplers(r, board, samplers=(('e', 0),))
        self.assertIn('range', str(cm.exception))
        res = b.calibrate_samplers(r, board, samplers=(('d', 0),))
        self.assertLessEqual(abs(res[('d', 0)]['code'] - 512), 2)

    def test_deaf_sampler_raises(self):
        r, board, spi = sampler_setup(deaf=True)
        with self.assertRaises(b.CalibrationError) as cm:
            b.calibrate_samplers(r, board, samplers=(('d', 0),))
        self.assertIn('sensitiv', str(cm.exception))

    def test_rf_refused(self):
        r, board, spi = sampler_setup(chip='rf')
        with self.assertRaises(ValueError):
            b.calibrate_samplers(r, board, samplers=(('d', 0),))
        self.assertEqual(spi.log, [])

    def test_find_toggle_point_is_pure(self):
        calls = []

        def program(code):
            calls.append(code)

        def measure(samples):
            return 0.5 + 0.02 * (calls[-1] - 300.4)

        x = b.find_toggle_point(program, measure)
        self.assertEqual((x['code'], x['bracket']), (300, (300, 301)))
        self.assertGreater(x['slope'], 0)

    def test_find_toggle_point_decreasing(self):
        calls = []

        def program(code):
            calls.append(code)

        def measure(samples):
            return 0.5 - 0.02 * (calls[-1] - 77.6)

        x = b.find_toggle_point(program, measure)
        self.assertEqual(x['code'], 78)
        self.assertLess(x['slope'], 0)


class CdrBoard(FakeBoard):
    """pt_cdr idle-drift model: cdr.ac3.otr magnitude x 1/8 vote, sign bit 5 subtracts; the FLL hands over with the ring
    at the biased target (rx_fll_error = last accepted count - target) once `done_after_us` passed since the restart."""

    def __init__(self, spi, offset_votes=0.5, err=0, lost=False, done_after_us=120, deaf=False, stale_us=20):
        super().__init__(spi)
        self.offset_votes, self.err, self.lost, self.done_after_us, self.deaf = offset_votes, err, lost, done_after_us, deaf
        self.since_restart, self.last_restart, self.stale_us = 0, None, stale_us

    def _sync(self):
        bit = self.spi.active[A_WRXLOOP] & 1
        if self.last_restart is None:
            self.last_restart = bit
        elif bit != self.last_restart:
            self.last_restart, self.since_restart = bit, 0

    def _tick(self, t):
        self._sync()
        self.since_restart += t

    def _on_read(self, addr):
        self._sync()
        if addr == A_RXFLAGS:                 # status.wired.rx_flags sits at 0xF9 [15:8]
            done = self.since_restart >= self.done_after_us
            stale = self.since_restart < self.stale_us      # the previous run's fll_done clears a little after the restart
            return (((1 << 0) if done or stale else 0) | ((1 << 1) if done and self.lost else 0)) << 8   # {.., fll_lost, fll_done}
        if addr == A_RXFLLERR:
            return self.err & 0x3FFF
        return None

    def cdr_idle_vote(self):
        self.timeline.append(('measure', 'vote'))
        if self.deaf:
            return self.offset_votes
        otr = field_in(self.spi.active[A_OTR], b.OTR_FIELD)
        return self.offset_votes - (otr & 31) * 0.125 * (-1 if otr & 32 else 1)


def cdr_setup(**kw):
    return make('wired', CdrBoard, **kw)


class TestCdrOtr(unittest.TestCase):
    def test_centers_positive_idle_drift(self):
        r, board, spi = cdr_setup(offset_votes=0.5)
        r.set(**{'cdr.state.state': 2}); r.commit()
        out = b.center_cdr_votes(r, board)
        self.assertEqual((out['otr'], out['magnitude'], out['sign']), (4, 4, 0))
        self.assertLessEqual(abs(out['drift_votes']), out['tol'])
        self.assertEqual(out['untrimmed_drift_votes'], 0.5)
        self.assertFalse(out['flagged'])
        self.assertEqual(field_in(spi.active[A_OTR], b.OTR_FIELD), 4)
        self.assertEqual(spi.active[A_CDRSTATE], 2)

    def test_centers_negative_idle_drift(self):
        r, board, spi = cdr_setup(offset_votes=-0.9)
        out = b.center_cdr_votes(r, board)
        self.assertEqual(out['sign'], 1)
        self.assertIn(out['magnitude'], (7, 8))
        self.assertLessEqual(abs(out['drift_votes']), out['tol'])
        self.assertEqual(field_in(spi.active[A_OTR], b.OTR_FIELD), out['otr'])
        self.assertEqual(out['otr'] >> 5, 1)

    def test_untrimmed_within_tolerance_stays_at_zero(self):
        r, board, spi = cdr_setup(offset_votes=0.05)
        out = b.center_cdr_votes(r, board)
        self.assertEqual((out['otr'], out['measures']), (0, 1))
        self.assertEqual({field_in(d, b.OTR_FIELD) for d in spi.writes(A_OTR)}, {0})

    def test_full_scale_offset_is_in_range(self):
        for off in (-3.875, 3.875, -3.9, 3.9):
            r, board, spi = cdr_setup(offset_votes=off)
            out = b.center_cdr_votes(r, board)
            self.assertEqual(out['magnitude'], 31)
            self.assertLessEqual(abs(out['drift_votes']), out['tol'])
            self.assertTrue(out['flagged'])

    def test_range_exhausted_raises(self):
        r, board, spi = cdr_setup(offset_votes=5.0)
        with self.assertRaises(b.CalibrationError) as cm:
            b.center_cdr_votes(r, board)
        self.assertIn('31', str(cm.exception))
        self.assertEqual(spi.active[A_CDRSTATE], 0)

    def test_trim_without_effect_raises(self):
        r, board, spi = cdr_setup(offset_votes=0.5, deaf=True)
        with self.assertRaises(b.CalibrationError) as cm:
            b.center_cdr_votes(r, board)
        self.assertIn('effect', str(cm.exception))
        self.assertEqual(field_in(spi.active[A_OTR], b.OTR_FIELD), 0)

    def test_code_over_12_is_flagged(self):
        r, board, spi = cdr_setup(offset_votes=2.0)
        out = b.center_cdr_votes(r, board)
        self.assertEqual(out['magnitude'], 16)
        self.assertTrue(out['flagged'])
        self.assertLessEqual(abs(out['drift_votes']), out['tol'])

    def test_otr_written_while_cdr_stopped_measured_while_active(self):
        r, board, spi = cdr_setup(offset_votes=0.5)
        b.center_cdr_votes(r, board)
        writes = [i for i, e in enumerate(spi.log) if len(e) == 3 and e[0] == 0x80 and e[1] == A_OTR]
        measures = [i for i, e in enumerate(spi.log) if e == ('measure', 'vote')]
        self.assertGreaterEqual(len(writes), 3)
        self.assertGreaterEqual(len(measures), 3)
        for i in writes:
            self.assertEqual(spi.active_at(i)[A_CDRSTATE], 0, i)
        for j in measures:
            self.assertEqual(spi.active_at(j)[A_CDRSTATE], 2, j)
            last_otr_write = [i for i in writes if i < j][-1]
            self.assertEqual(field_in(spi.active_at(j)[A_OTR], b.OTR_FIELD), field_in(spi.log[last_otr_write][2], b.OTR_FIELD), j)
        self.assertEqual(spi.active[A_CDRSTATE], 0)

    def test_restores_the_active_cdr_state(self):
        r, board, spi = cdr_setup(offset_votes=0.5)
        r.set(**{'cdr.state.state': 2}); r.commit()
        b.center_cdr_votes(r, board)
        self.assertEqual(spi.active[A_CDRSTATE], 2)

    def test_vote_tolerance_argument(self):
        r, board, spi = cdr_setup(offset_votes=0.3)
        out = b.center_cdr_votes(r, board, tol=0.5)
        self.assertEqual(out['otr'], 0)


class TestFllHandover(unittest.TestCase):
    def test_rx_flags_bits_follow_the_spec_string(self):
        self.assertEqual((b.FLL_DONE_BIT, b.FLL_LOST_BIT), (0, 1))
        self.assertEqual(b.status_bit('status.wired.rx_flags', 'slm_seen'), 7)
        self.assertTrue(b.STATUS['status.wired.rx_flags']['meaning'].endswith('fll_lost, fll_done}'))

    def test_zero_ppm_is_refused_as_not_strictly_slow(self):
        r, board, spi = cdr_setup()
        with self.assertRaisesRegex(b.HandoverError, 'strictly slow'):
            b.aim_slow_handover(r, board, ppm=0.0)
        self.assertEqual(spi.log, [])

    def test_aims_slow_by_biasing_the_counter_target(self):
        r, board, spi = cdr_setup()
        r.set(**{'cdr.state.state': 2}); r.commit()
        restart_before = r.get('wrx.loop.restart')
        out = b.aim_slow_handover(r, board, ppm=-1500)
        self.assertEqual((out['nominal_target'], out['target']), (1024, 1022))
        self.assertAlmostEqual(out['ppm'], -1953.125, delta=1)
        self.assertEqual(field_in(spi.active[A_FCB], 'debug.freq_count_b.target'), 1022)
        self.assertEqual(field_in(spi.active[A_WRXLOOP], 'wrx.loop.restart'), 1 - restart_before)
        self.assertGreaterEqual(board.waited_us, board.done_after_us)
        self.assertGreaterEqual(out['waited_us'], board.done_after_us)
        target_writes = [i for i, e in enumerate(spi.log) if len(e) == 3 and e[0] == 0x80 and e[1] == A_FCB]
        restart_writes = [i for i, e in enumerate(spi.log) if len(e) == 3 and e[0] == 0x80 and e[1] == A_WRXLOOP and field_in(e[2], 'wrx.loop.restart') == 1 - restart_before]
        self.assertLess(target_writes[0], restart_writes[0])
        first_flags_read = [i for i in spi.reads(A_RXFLAGS)][0]
        self.assertEqual(spi.log[first_flags_read - 1], ('wait', 50))     # stale fll_done of the previous run

    def test_fast_side_aim_refused_before_any_write(self):
        r, board, spi = cdr_setup()
        for ppm in (1000, 0.5, -3100, -5000):
            with self.subTest(ppm=ppm), self.assertRaises(b.HandoverError):
                b.aim_slow_handover(r, board, ppm=ppm)
        self.assertEqual(spi.log, [])

    def test_handover_outside_the_window_raises(self):
        r, board, spi = cdr_setup(err=4)
        with self.assertRaises(b.HandoverError) as cm:
            b.aim_slow_handover(r, board, ppm=-1500)
        self.assertIn('+1953', str(cm.exception))
        r, board, spi = cdr_setup(err=-2)
        with self.assertRaises(b.HandoverError):
            b.aim_slow_handover(r, board, ppm=-3000)

    def test_fll_lost_raises(self):
        r, board, spi = cdr_setup(lost=True)
        with self.assertRaises(b.HandoverError) as cm:
            b.aim_slow_handover(r, board)
        self.assertIn('lost', str(cm.exception))

    def test_fll_never_done_times_out(self):
        r, board, spi = cdr_setup(done_after_us=10_000)
        with self.assertRaises(b.HandoverError) as cm:
            b.aim_slow_handover(r, board, timeout_us=2000)
        self.assertIn('not done', str(cm.exception))
        self.assertGreaterEqual(board.waited_us, 2000)

    def test_window_too_coarse_for_the_aim_raises(self):
        r, board, spi = cdr_setup()
        r.set(**{'debug.freq_count_b.target': 256}); r.commit()
        with self.assertRaises(b.HandoverError) as cm:
            b.aim_slow_handover(r, board, ppm=-3000)
        self.assertIn('window', str(cm.exception))

    def test_longer_window_resolves_the_aim(self):
        r, board, spi = cdr_setup()
        r.set(**{'debug.freq_count_b.target': 4096}); r.commit()
        out = b.aim_slow_handover(r, board, ppm=-3000)
        self.assertEqual(out['target'], 4084)
        self.assertTrue(-3000 <= out['ppm'] <= 0)

    def test_error_counts_are_signed_and_relative_to_the_nominal_target(self):
        r, board, spi = cdr_setup()
        for err, want in ((-2, -1953.125), (2, 1953.125), (0x3FFF, -976.5625), (0x2000, -8000000.0)):
            board.err = err
            self.assertAlmostEqual(b.fll_handover_ppm(r), want, places=3)
        self.assertEqual(b.signed(0x3FFF, 14), -1)
        self.assertEqual(b.signed(0x2000, 14), -8192)
        self.assertEqual(b.signed(5, 14), 5)


class TestGuardedRegsIsRegs(unittest.TestCase):
    def test_commit_error_and_shadow_behave_as_regs(self):
        r, board, spi = make()
        r.set(**{'core.aosc.enable': 1})
        self.assertEqual(r.get('core.aosc.enable'), 1)
        self.assertEqual(spi.active[addr_of('core.aosc.enable')] & 1, 0)
        r.commit()
        self.assertEqual(spi.active[addr_of('core.aosc.enable')] & 1, 1)
        r.set(**{'core.biasgen.ref_sel_fine': 1})
        spi.reject_commits.append(0x1D)
        with self.assertRaises(CommitError):
            r.commit()
        self.assertEqual(field_in(spi.active[addr_of('core.biasgen.ref_sel_vbg')], 'core.biasgen.ref_sel_fine'), 0)


if __name__ == '__main__':
    unittest.main()
