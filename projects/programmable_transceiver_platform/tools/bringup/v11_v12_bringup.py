"""v11 / v12 silicon bring-up sequencer for pt_wired and pt_rf: the hardware guardrails spec/bring-up.md names and that a
dead-looking or stranded die traces to. Builds on `regs.Regs` (host shadow, commit with the ERROR_INFO check, SCLK
padding) over the abstract `spi.xfer(cmd, addr, data)` / `board.wait_us(t)` interface of sequence.py. Every code is read
from spec/register-map.json through `regs.FIELDS` / `regs.MAP`; none is hard-coded from the issue text.

Guardrails, each a software refusal raised before the first SPI write, on top of what the register file rejects:
- B54 bandgap interlock (spec/bring-up.md section 4 steps 1-3, spec/risk-register.md PWR-14): `pt_bgap_interlock` counts
  SCLK, which runs only in transfers, so after `core.biasgen.ena` / `core.refchain.bgap_ena` the host waits >= 100 us AND
  clocks >= 256 SCLK (nine 32-clock ID reads through `Regs.clocks`) before `ref_sel_vbg` and every `dist_en_*` leave 0.
  Until then they read back as written but are held 0; DBG_OBS sel 12 (bandgap_ok) shows it.
- CM-1 PLL-free HOST_CLK bypasses (register-map.md 0x42 `host_clk`: the map accepts 0 stopped, 1 internal_pll and 5
  host_follow only): `ref_in` (2) and `h2d_direct` (6) reach chip top on pins nobody bound (pt_wired: the unbound
  `c_clockmux_cs[0]` / `[1]`, pt_rf: the unbound `c_cdr_fup` / `c_cdr_fdn`), so HOST_CLK stops. `HostClkUnwired` is raised
  instead, and `configure_pll_free_host_clk` takes the wired route: `debug.clk_select.wire_line` = ref_in / aux_clk, then
  `clockmux.config.host_prescale`, with `host_clk` = internal_pll; all three are break-before-make fields and go through
  their 0 code.
- ATB1 (spec/observation.md code table): pt_wired `VREG_TX` is code 6 (INT-04 F5, the pll_vreg2 20 k tap; OBS-4 closed for
  VREG_TX). Code 37 is `vreg_tx` on pt_rf (F3) but sits on VCM_MASTER behind a conv-island gate that pt_wired does not
  have (OBS-6, DBG-04 (1)): it never closes and is refused on pt_wired. On pt_rf it closes only with the `conv` island on
  (its ATB group `pll_conv` is conv-gated while `pll_vreg2` sits on `RAIL_pll`: [BUG-3]) and `debug.atb.atb1` commits are
  ungated in RTL (observation.md "ATB1 ungated"), so `check_atb1` refuses code 37 while `debug.island_power.conv` is 0 and
  `read_vreg_tx` needs `pll` on both chips as well. From the island side, `GuardedRegs.set` refuses a `debug.island_power` write
  that switches off an island the VREG_TX code it leaves selected needs (`check_atb1_islands`: code 6 with `pll` on pt_wired,
  code 37 with `pll` or `conv` on pt_rf), so a selected code is deselected first (`deselect_atb1`). Only that 1 -> 0 change is
  refused, and the rule covers the VREG_TX leaves alone (`ATB1_VREG_TX`, `ATB1_NEEDS_CONV`, `VREG_TX_ISLANDS`), the scope
  [BUG-3] states the hazard for, not every leaf of `MAP['atb_groups']['atb1']`. Codes 41 (`CDR_VCTRL`, the INT-04 F4 leaf that
  closed OBS-5: "the loop node itself ... the only gate is the leaf's own switch") and 24 (`pt_ctle.atb_ctle_pbias`) are
  the unbuffered leaves of DBG-04 (4): "a pre-shunted 0 V bus can break lock" and "replica-bias oscillation ... unsimulated".
  They are refused on pt_wired while `cdr.state.state` is active, which is where DBG-04's lock loss applies; on pt_rf
  code 41 is the gated LO VTUNE tap (INT-04 F1) and is not refused. `debug.atb.atb1` is break-before-make: through 0.
- CLK_OBS (risk-register INT-04, "v11 RF"): with divider_log2 = 0 the 10 pF pad lost edges on sources 8 and 14; "use
  code 2 initially (5/5 on both) and commit off between sources". Enforced: divider_log2 >= 2 and `source` = 0 committed
  between two sources (spec/bring-up.md section 7, CDR restart diagnostic).
- CDR lock source (spec/v11-status.md, docs/reviews/evidence/v12_rf_release/xor_audit_rf_v12_cnv09.json):
  v11 and v12 use the V11 pt_pll_ring. Its analog LOCK can chatter during acquisition and assert during HOLD.
  Use `wrx.loop.freq_source` = counter_lock (2, the pt_freq_count lock on PLL_CDR_FBCK) for hand-over and
  CLK_OBS 14 for recovered frequency. DBG_OBS 48 reports the raw analog LOCK level for diagnostics.
  pt_rf has no `wrx.*` field: the register part is pt_wired only, CLK_OBS 14 is on both chips.
- CDR / line-PLL ring band (`ring_c.config.band`, `ring_l.config.band`; docs/reviews/evidence/v13_wired_verification/
  pll_ring_band0_and_vfloor_audit.json): on `pt_rf` (both `ring_c` line-PLL / `host_follow` with `line_pll` = 1 and
  `ring_l` TX-ring `D-HF` host-follow) and in `pt_wired` high-rate CDR modes (> 625 MHz, 3.0-3.24 Gb/s), keep `band` = 1
  across FF, TT and SS (the internal uA PFD + charge pump drives VCTRL in line-PLL mode, and > 625 MHz already locks
  above `pt_vfloor`'s 1.16 V knee, while `band` = 0 saturates at 599.2 MHz at SS 3.15 V / 85 C). In `pt_wired` data CDR
  at <= 625 MHz (`line_pll` = 0, HOLD = 1), `select_cdr_band` tries `band` = 0 first during FLL pre-lock (lifting TT/FF
  600 MHz VCTRL from 1.06-1.21 V to 1.25-1.51 V, clear of `pt_vfloor` leakage against `pt_cdr`'s nA OTA), verifies both
  the `freq_count_a` `cdr_ring_fbck` counter and `VREG - VCTRL >= 0.40 V` on ATB1 (code 41 vs code 6 / 9 while parked in
  `cdr.state` = warm so DBG-04 (4) is respected), and falls back to `band` = 1 on slow SS dies where `band` = 0 runs out
  of VCO ceiling or VCTRL headroom.
- WRX-01 calibration at the operating common mode (spec/risk-register.md WRX-01, WRX-02, WRX-03): the eight samplers of
  `pt_slicer` r7 (`ws_sa` D0..3, `ws_sae` E0..3) are trimmed one register each (`slicer.offset.trim_d0..d3` / `trim_e0..e3`,
  direct live fields, 10 bits) by a 2-phase search for the 50 % toggle point; a uniform code on both kinds is what
  WRX-01 shows failing ("uniform n5 trim on all eight samplers still gave 304 mismatches"). Then the pt_cdr r13 OTA offset
  trim `cdr.ac3.otr` (otr[4:0] + sign bit 5, 1/8 vote LSB) nulls the idle (zero-vote) drift, and the FLL hands over on
  the slow side within [-3000, 0] ppm: WRX-01's bring-up rule "aim the FLL hand-over slow" (the loop locks from
  -4950 ppm and diverges from +3200 ppm). The FLL nulls `count - target` of frequency counter b, so the hand-over is
  aimed by biasing `debug.freq_count_b.target`; `status.wired.rx_fll_error` is the last accepted error, + = ring fast.

MODEL STATUS (repo rule: no claim without simulation or layout evidence): the tests model a sampler as a threshold with a
stated mV-per-code (0.15 mV per code, mid-scale 512 = 0 mV; the published coarse trim codes p7 / n7 reach -76.3 / +68.6 mV,
analog/wired_rx/README.md pt_slicer r7) and the OTA trim as a linear 1/8 vote per code. Both are models of the issue's test
scenario (-36 mV on D0..3, -66 mV on E0..3), not a measured or simulated silicon result, and no silicon-performance claim
may be drawn from them. The physical trim is coarse-per-side + fine (`trim_<d|e><k>_{p0..2, n0..2, f0..3}`) and its
code-to-mV law is not characterised; WRX-02 asks for the trim to be calibrated at the operating common mode.
"""
import math
from regs import Regs, FIELDS, STATUS, MAP, A_CFGERR

SCLK_PER_XFER = 32                                   # SPI ABI: one 32-clock transaction per CS_N low period
B54_WAIT_US, B54_SCLK = 100, 256                     # bring-up.md section 4 step 2 (B54, CB8-9)
B54_READS = 9                                        # "nine 32-clock ID reads" (288 SCLK; 8 would be exactly 256)
B54_DBG_OK = 4 + MAP['obs_status'].index('bandgap_ok')     # DBG_OBS sel 12
CONV_ACTIVE_FIELDS = ('adc_i.state.state', 'adc_q.state.state', 'dac_i.state.state', 'dac_q.state.state', 'refbuf.state.state')
HOST_CLK_FIELD = 'debug.clk_select.host_clk'
HOST_CLK_VALUES = FIELDS[HOST_CLK_FIELD]['values']
HOST_CLK_UNWIRED = (HOST_CLK_VALUES.index('ref_in'), HOST_CLK_VALUES.index('h2d_direct'))     # CM-1 bypasses: 2, 6
HOST_CLK_INTERNAL_PLL = HOST_CLK_VALUES.index('internal_pll')                                 # 1
WIRE_LINE_FIELD = 'debug.clk_select.wire_line'
WIRE_LINE_VALUES = FIELDS[WIRE_LINE_FIELD]['values']
HOST_PRESCALE_FIELD = 'clockmux.config.host_prescale'
HOST_PRESCALE_VALUES = FIELDS[HOST_PRESCALE_FIELD]['values']                                  # stopped, 2, 4, 8, 16
ATB0_FIELD, ATB1_FIELD = 'debug.atb.atb0', 'debug.atb.atb1'
ATB1 = {n['name']: n['code'] for n in MAP['atb_nodes']}
ATB1_VREG_TX = {'wired': ATB1['vdd_lo_vreg_tx'], 'rf': ATB1['vreg_tx']}                         # INT-04 F5 / F3
ATB1_CONV_GATED = {'wired': (ATB1['vreg_tx'],)}                                                # OBS-6, DBG-04 (1)
ATB1_GROUP = {c: g['name'] for g in MAP['atb_groups']['atb1'] for c in g['codes']}             # atb1_grp[g] = OR of its gated leaves
ATB1_NEEDS_CONV = {'rf': (ATB1['vreg_tx'],)}                                                   # [BUG-3], INT-04 F3
ATB1_UNBUFFERED_WIRED = (ATB1['lo_vtune_cdr_vctrl'], ATB1['ctle_bias'])                        # DBG-04 (4)
ISLAND_POWER = 'debug.island_power'
ISLAND_FIELD = {f['field']: f['name'] for f in MAP['fields'] if f['group'] == ISLAND_POWER}    # conv -> debug.island_power.conv
VREG_TX_ISLANDS = {'wired': ('pll',), 'rf': ('pll', 'conv')}                                   # pll_vreg2 on RAIL_pll; conv: [BUG-3]
CDR_STATE_FIELD = 'cdr.state.state'
CDR_WARM = FIELDS[CDR_STATE_FIELD]['values'].index('warm')
CDR_ACTIVE = FIELDS[CDR_STATE_FIELD]['values'].index('active')
CONV_SAMPLE_FIELD = 'debug.clk_select.conv_sample'
HOST_CLK_HOST_FOLLOW = HOST_CLK_VALUES.index('host_follow')                                   # 5
CONV_SAMPLE_HOST_FOLLOW = FIELDS[CONV_SAMPLE_FIELD]['values'].index('host_follow')             # 5
RING_C_BAND_FIELD = 'ring_c.config.band'
RING_C_LINE_PLL_FIELD = 'ring_c.config.line_pll'
RING_C_MODULUS_FIELD = 'ring_c.config.modulus'
RING_C_MODULUS_VALUES = FIELDS[RING_C_MODULUS_FIELD]['values']                                 # 16, 8, 4, 10, 5
RING_L_BAND_FIELD = 'ring_l.config.band'
PLLVREG_RX_BYPASS_FIELD = 'pllvreg.config.rx_bypass'
FCA_SOURCE_FIELD, FCA_WINDOW_FIELD = 'debug.freq_count_a.source', 'debug.freq_count_a.window'
FCA_SOURCE_VALUES = FIELDS[FCA_SOURCE_FIELD]['values']
FCA_TX_FBCK = FCA_SOURCE_VALUES.index('tx_ring_fbck')                                          # 1
FCA_CDR_FBCK = FCA_SOURCE_VALUES.index('cdr_ring_fbck')                                        # 2
FCA_WINDOW_VALUES = FIELDS[FCA_WINDOW_FIELD]['values']                                         # 256, 1024, 2048, 4096
FCA_COUNT_STATUS = 'status.freq_count_a.count'
ATB1_CDR_VCTRL = ATB1['lo_vtune_cdr_vctrl']                                                    # 41 (pt_wired CDR_VCTRL)
ATB1_PLL_RAIL = ATB1['pll_vdd_sw_sense']                                                       # 9  (RAIL_pll when rx_bypass=1)
CDR_BAND0_MAX_HZ = 625e6                                                                       # > 625 MHz modes use band 1
CDR_VCTRL_MARGIN_V = 0.40                                                                      # VCTRL <= VREG - 0.40 V
CONV_ACTIVE = {n: FIELDS[n]['values'].index('active') for n in CONV_ACTIVE_FIELDS}
CLK_OBS_SOURCE_FIELD, CLK_OBS_DIV_FIELD = 'debug.clk_obs.source', 'debug.clk_obs.divider_log2'
CLK_OBS_VALUES = FIELDS[CLK_OBS_SOURCE_FIELD]['values']
CLK_OBS_CDR = CLK_OBS_VALUES.index('cdr_recovered')                                            # 14
CLK_OBS_MIN_DIV = 2                                                                            # INT-04
DBG_OBS_FIELD = 'debug.dbg_obs.sel0'
DBG_OBS = {n: 4 + i for i, n in enumerate(MAP['obs_status'])}
DBG_OBS.update({n: 37 + i for i, n in enumerate(MAP['wire_status'])})                           # 37+n = wire_status[n]
DBG_OBS_PLL_CDR_LOCK = DBG_OBS['pll_cdr_lock']                                                 # 48
FREQ_SOURCE_FIELD = 'wrx.loop.freq_source'
FREQ_SOURCE_VALUES = FIELDS[FREQ_SOURCE_FIELD]['values']                                       # fll_done, ring_lock, counter_lock, forced
FREQ_SOURCE_DEFAULT = 'counter_lock'
RESTART_FIELD = 'wrx.loop.restart'
V11, V12 = 'v11', 'v12'
REVISIONS = (V11, V12)
SAMPLERS = tuple((kind, k) for kind in 'de' for k in range(4))
TRIM_FIELD = {s: f'slicer.offset.trim_{s[0]}{s[1]}' for s in SAMPLERS}
TRIM_CODES = FIELDS[TRIM_FIELD[('d', 0)]]['maximum'] + 1                                       # 0x8B-0x92, 10 bits
OTR_FIELD = 'cdr.ac3.otr'
OTR_MAG_BITS = FIELDS[OTR_FIELD]['bits'] - 1                                                   # otr[4:0] + sign (bit 5)
OTR_SIGN = 1 << OTR_MAG_BITS
OTR_MAX = (1 << OTR_MAG_BITS) - 1                                                              # 31
OTR_FLAG_CODE = 12                                                                             # vote-gain compression beyond about code 12
FCB_TARGET_FIELD = 'debug.freq_count_b.target'
FLL_ERROR_STATUS = 'status.wired.rx_fll_error'
RX_FLAGS_STATUS = 'status.wired.rx_flags'


def status_bit(name, flag):
    """Bit index of `flag` in a status field whose map `meaning` is '{msb, ..., lsb}' (the map lists the MSB first)."""
    names = [n.strip() for n in STATUS[name]['meaning'].strip('{}').split(',')]
    assert len(names) == STATUS[name]['bits'], (name, names)
    return len(names) - 1 - names.index(flag)


FLL_LOST_BIT = status_bit(RX_FLAGS_STATUS, 'fll_lost')                                         # 1
FLL_DONE_BIT = status_bit(RX_FLAGS_STATUS, 'fll_done')                                         # 0
HANDOVER_PPM = (-3000.0, 0.0)                                                                  # WRX-01: aim the hand-over slow


class BringupError(Exception):
    pass


class InterlockError(BringupError, RuntimeError):
    pass


class HostClkUnwired(BringupError, ValueError):
    pass


class Atb1Refused(BringupError, ValueError):
    pass


class Atb1Rejected(BringupError, RuntimeError):
    pass


class ClkObsRefused(BringupError, ValueError):
    pass


class LockSourceRefused(BringupError, ValueError):
    pass


class CdrLockError(BringupError, RuntimeError):
    pass


class CalibrationError(BringupError, RuntimeError):
    pass


class HandoverError(BringupError, RuntimeError):
    pass


def signed(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


def check_island_power(r, islands, what, *, updates=None):
    """Require the islands in the host shadow and after any field updates in the same set()."""
    updates = updates or {}
    off = []
    for island in islands:
        field = ISLAND_FIELD[island]
        current = r.get(field)
        requested = updates.get(field, current)
        if not current or not (requested & FIELDS[field]['store_mask']):
            off.append(field)
    if off:
        raise Atb1Refused(f'{what}: {", ".join(field + " = 0" for field in off)} on pt_{r.chip}, the island switch is open and '
                          f'ATB1 would float; set {", ".join(field + " = 1" for field in off)} first and keep the required islands on')


def check_atb_word(r, updates):
    """RTL accepts both selectors at 0x4A together. A bad companion code also rejects a deselect."""
    for bus, missing in MAP['chip_atb_no_leaf'][r.chip].items():
        field = f'debug.atb.{bus}'
        code = updates.get(field, r.get(field))
        if code not in FIELDS[field]['allowed'] or code in missing:
            raise Atb1Refused(f'{field} code {code} is unavailable on pt_{r.chip}')


def check_atb1(r, code, *, updates=None):
    """Refuse the ATB1 codes the spec rules out for this chip and state (module docstring, ATB1)."""
    if code in ATB1_CONV_GATED.get(r.chip, ()):
        raise Atb1Refused(f'ATB1 code {code} (vreg_tx) is conv-gated on pt_{r.chip} and never closes (OBS-6, DBG-04): '
                          f'read VREG_TX on code {ATB1_VREG_TX[r.chip]} (INT-04 F5)')
    if code in ATB1_NEEDS_CONV.get(r.chip, ()):
        check_island_power(r, ('conv',), f'ATB1 code {code} (vreg_tx) is in ATB group {ATB1_GROUP[code]}, gated by conv island '
                                         f'power ([BUG-3], INT-04 F3)', updates=updates)
    if code in ATB1_UNBUFFERED_WIRED and r.chip == 'wired' and r.get(CDR_STATE_FIELD) == CDR_ACTIVE:
        raise Atb1Refused(f'ATB1 code {code} is an unbuffered leaf (DBG-04 (4): a pre-shunted bus can break CDR lock) and '
                          f'{CDR_STATE_FIELD} is active: stop the CDR first or probe with data recovery off')


def atb1_islands(chip, code):
    """Islands ATB1 `code` needs for as long as it is selected on pt_<chip>: the VREG_TX leaves (`VREG_TX_ISLANDS`) and the
    conv-gated ones (`ATB1_NEEDS_CONV`); no other leaf of MAP['atb_groups']['atb1'] (module docstring, ATB1)."""
    islands = VREG_TX_ISLANDS[chip] if code == ATB1_VREG_TX[chip] else ()
    if code in ATB1_NEEDS_CONV.get(chip, ()) and 'conv' not in islands:
        islands += ('conv',)
    return islands


def check_atb1_islands(r, updates):
    """Refuse, before any SPI write, a set() that switches off an island the ATB1 code it leaves selected needs: the island
    direction of `check_atb1`. Only a 1 -> 0 change is refused, so an island that is already off can still be enabled under
    the selected code, and a call that deselects the code may power the island down in the same commit."""
    code = updates.get(ATB1_FIELD, r.get(ATB1_FIELD))
    on = [i for i in atb1_islands(r.chip, code) if r.get(ISLAND_FIELD[i])]
    if on:
        gated = '' if code not in ATB1_NEEDS_CONV.get(r.chip, ()) else f', ATB group {ATB1_GROUP[code]} is conv-gated ([BUG-3])'
        check_island_power(r, on, f'ATB1 code {code} is selected and senses VREG_TX (INT-04 F3 / F5: pll_vreg2 sits on RAIL_pll{gated}); '
                                  f'deselect it with deselect_atb1() before powering an island down', updates=updates)


def check_ring_lock(code):
    if code == FREQ_SOURCE_VALUES.index('ring_lock'):
        raise LockSourceRefused(f'{FREQ_SOURCE_FIELD} = ring_lock: v11 and v12 use the V11 analog lock indicator '
                                f'(spec/v11-status.md). Use counter_lock for hand-over or measure CLK_OBS {CLK_OBS_CDR}')


class GuardedRegs(Regs):
    """regs.Regs whose set() refuses the unwired / unsafe codes before the first SPI write, whatever the caller is."""

    def set(self, **fields):
        if self.chip == 'wired' and FREQ_SOURCE_FIELD in fields:
            check_ring_lock(fields[FREQ_SOURCE_FIELD])
        host = fields.get(HOST_CLK_FIELD)
        if host in HOST_CLK_UNWIRED:
            raise HostClkUnwired(f'{HOST_CLK_FIELD} = {host} ({HOST_CLK_VALUES[host]}) is a CM-1 PLL-free bypass that reaches '
                                f'chip top on unbound pins (pt_wired c_clockmux_cs[0] / [1], pt_rf c_cdr_fup / c_cdr_fdn): '
                                f'HOST_CLK would stop and the register file rejects it; use configure_pll_free_host_clk()')
        if ATB0_FIELD in fields or ATB1_FIELD in fields:
            check_atb_word(self, fields)
        if ATB1_FIELD in fields:
            check_atb1(self, fields[ATB1_FIELD], updates=fields)
        check_atb1_islands(self, fields)
        div = fields.get(CLK_OBS_DIV_FIELD)
        if div is None and fields.get(CLK_OBS_SOURCE_FIELD):
            div = self.get(CLK_OBS_DIV_FIELD)     # a live source written alone commits with the divider already in place
        if div is not None and div < CLK_OBS_MIN_DIV:
            raise ClkObsRefused(f'{CLK_OBS_DIV_FIELD} = {div} < {CLK_OBS_MIN_DIV}: the CLK_OBS pad lost edges at code 0 '
                                f'(INT-04); use code {CLK_OBS_MIN_DIV} or more')
        super().set(**fields)


def bias_interlock(r, board, wait_us=B54_WAIT_US, reads=None, log=print):
    """bring-up.md section 4 steps 1-3 (B54): bandgap enables, >= 100 us AND >= 256 SCLK of ID reads, then the reference
    selects. Refuses, before any SPI write, a shorter wait or fewer SCLK, and a `bgap_ena` 0 -> 1 while conv / refbuf are
    active (MOD-17: `c_refbuf_en` is not gated by the interlock). When the board has `dbg_obs0()`, DBG_OBS sel 12
    (bandgap_ok) must read 1 afterwards, else the bias never released and the chip would look dead (PWR-14)."""
    reads = B54_READS if reads is None else reads
    if wait_us < B54_WAIT_US:
        raise InterlockError(f'B54: wait {wait_us} us after the bandgap enable < {B54_WAIT_US} us (bring-up.md section 4)')
    if reads * SCLK_PER_XFER < B54_SCLK:
        raise InterlockError(f'B54: {reads} reads clock {reads * SCLK_PER_XFER} SCLK < {B54_SCLK}: the bandgap interlock '
                            f'would hold ref_sel_vbg and dist_en_* at 0 and the chip looks dead (PWR-14)')
    if r.chip == 'rf' and not r.get('core.refchain.bgap_ena') and any(r.get(n) == CONV_ACTIVE[n] for n in CONV_ACTIVE_FIELDS):
        raise InterlockError('MOD-17: never toggle bgap_ena 0 -> 1 while conv / refbuf are active (bring-up.md section 4)')
    r.set(**{'core.biasgen.ena': 1, 'core.refchain.bgap_ena': 1}); r.commit()
    board.wait_us(wait_us)
    r.clocks(reads)
    r.set(**{'core.biasgen.ref_sel_vbg': 1, 'core.biasgen.ref_sel_coarse': 1}); r.commit()
    out = dict(wait_us=wait_us, sclk=reads * SCLK_PER_XFER, bandgap_ok=None)
    if hasattr(board, 'dbg_obs0'):
        sel = r.get(DBG_OBS_FIELD)
        r.set(**{DBG_OBS_FIELD: B54_DBG_OK}); r.commit()
        out['bandgap_ok'] = board.dbg_obs0()
        r.set(**{DBG_OBS_FIELD: sel}); r.commit()
        if out['bandgap_ok'] != 1:
            raise InterlockError(f'B54: DBG_OBS sel {B54_DBG_OK} bandgap_ok = {out["bandgap_ok"]} after {wait_us} us and '
                                f'{out["sclk"]} SCLK: the interlock did not release (PWR-14)')
    log(f'4 bias on: {wait_us} us, {out["sclk"]} SCLK clocked, bandgap_ok {out["bandgap_ok"]}')
    return out


def configure_pll_free_host_clk(r, source, prescale, source_hz=None, log=print):
    """CM-1 PLL-free HOST_CLK without the unwired host_clk bypasses: `source` 'ref_in' or 'aux_clk' feeds the wire-line
    clock directly (`debug.clk_select.wire_line`), `clockmux.config.host_prescale` divides it by 2, 4, 8 or 16 and
    `host_clk` = internal_pll takes that divided clock. Needs the pll island on (the outputs are island-gated); aux_clk
    also needs the debug island (register-map rule 43, the commit checks it)."""
    if source not in ('ref_in', 'aux_clk'):
        raise ValueError(f'source {source!r}: expected ref_in or aux_clk')
    if prescale not in HOST_PRESCALE_VALUES[1:]:
        raise ValueError(f'prescale {prescale!r}: expected one of {HOST_PRESCALE_VALUES[1:]}')
    line, pre = WIRE_LINE_VALUES.index(source), HOST_PRESCALE_VALUES.index(prescale)
    target = {WIRE_LINE_FIELD: line, HOST_PRESCALE_FIELD: pre, HOST_CLK_FIELD: HOST_CLK_INTERNAL_PLL}
    zeros = {n: 0 for n, t in target.items() if r.get(n) not in (0, t)}
    if zeros:
        r.set(**zeros); r.commit()
    r.set(**target); r.commit()
    log(f'7 host clock: {source} / {prescale} -> HOST_CLK (host_clk = internal_pll, no ring PLL)')
    return dict(source=source, prescale=prescale, wire_line=line, host_prescale=pre,
                host_clk=HOST_CLK_INTERNAL_PLL, host_clk_hz=source_hz / prescale if source_hz else None)


def select_atb1(r, code):
    """Validate the replacement before breaking through 0. Check CONFIG_ERROR b0 after the write (OBS-IMPL-3)
    and commit the selection. An already-selected code commits nothing."""
    check_atb_word(r, {ATB1_FIELD: code})
    check_atb1(r, code)
    if r.get(ATB1_FIELD) == code:
        return code
    if r.get(ATB1_FIELD):
        r.set(**{ATB1_FIELD: 0}); r.commit()
    r.set(**{ATB1_FIELD: code})
    if r.read(A_CFGERR) & 1:
        r.write_reg(A_CFGERR, 0x7F); r.set(**{ATB1_FIELD: 0})
        raise Atb1Rejected(f'ATB1 code {code} rejected at write: no leaf on pt_{r.chip} (OBS-IMPL-3); bus returned to 0')
    r.commit()
    return code


def deselect_atb1(r):
    if r.get(ATB1_FIELD):
        r.set(**{ATB1_FIELD: 0}); r.commit()


def read_atb1(r, board, code):
    """Select `code`, read the pad with board.atb_read(code), deselect."""
    select_atb1(r, code)
    volts = board.atb_read(code)
    deselect_atb1(r)
    return volts


def read_vreg_tx(r, board):
    """INT-04 F5 / OBS-4: VREG_TX is ATB1 code 6 on pt_wired (the pll_vreg2 20 k tap, sense-gated by the pll island) and
    code 37 on pt_rf (F3, conv-island gated). Refused before any SPI write if the shadow has a required island off:
    pll_vreg2 sits on RAIL_pll (common.conn) and on pt_rf the leaf's group pll_conv is conv-gated ([BUG-3]).
    Commit the required islands before reading, including when VREG_TX is already selected in the shadow."""
    code = ATB1_VREG_TX[r.chip]
    check_island_power(r, VREG_TX_ISLANDS[r.chip], f'VREG_TX is ATB1 code {code} (INT-04 F3 / F5): pll_vreg2 sits on '
                                                    f'RAIL_pll, the conv island gates ATB group pll_conv ([BUG-3])')
    if r.get(ATB1_FIELD) == code:
        r.commit()  # select_atb1 skips the commit when the shadow already holds the code.
    return read_atb1(r, board, code)


def select_clk_obs(r, source, divider_log2=CLK_OBS_MIN_DIV):
    """CLK_OBS at divider_log2 >= 2 (INT-04); a running source is committed off before another one is selected, and the
    divider is in place before the source appears. Returns the source."""
    if divider_log2 < CLK_OBS_MIN_DIV:
        raise ClkObsRefused(f'{CLK_OBS_DIV_FIELD} = {divider_log2} < {CLK_OBS_MIN_DIV} (INT-04: pad loses edges at code 0)')
    if r.get(CLK_OBS_SOURCE_FIELD) not in (0, source):
        r.set(**{CLK_OBS_SOURCE_FIELD: 0, CLK_OBS_DIV_FIELD: divider_log2}); r.commit()
    r.set(**{CLK_OBS_SOURCE_FIELD: source, CLK_OBS_DIV_FIELD: divider_log2}); r.commit()
    return source


def lock_source_code(rev, source=None):
    """Return the requested v11/v12 hand-over source. Both revisions default to counter_lock (2)."""
    if rev not in REVISIONS:
        raise ValueError(f'revision {rev!r}: expected one of {REVISIONS}')
    name = FREQ_SOURCE_DEFAULT if source is None else source
    if isinstance(name, int) and not isinstance(name, bool) and 0 <= name < len(FREQ_SOURCE_VALUES):
        name = FREQ_SOURCE_VALUES[name]
    if name not in FREQ_SOURCE_VALUES:
        raise ValueError(f'{FREQ_SOURCE_FIELD} {source!r}: expected one of {FREQ_SOURCE_VALUES}')
    code = FREQ_SOURCE_VALUES.index(name)
    check_ring_lock(code)
    return code


def cdr_lock_source(r, rev, source=None, log=print):
    """Program `wrx.loop.freq_source` (pt_wired) while the CDR is stopped (the field is `update: stopped`), restore the
    CDR state and restart the frequency loop and word qualification (`wrx.loop.restart`, live)."""
    code = lock_source_code(rev, source)
    if r.chip != 'wired':
        raise ValueError(f'{FREQ_SOURCE_FIELD} is a pt_wired field; pt_{r.chip} has the CLK_OBS {CLK_OBS_CDR} route only')
    was = r.get(CDR_STATE_FIELD)
    if was:
        r.set(**{CDR_STATE_FIELD: 0}); r.commit()
    r.set(**{FREQ_SOURCE_FIELD: code}); r.commit()
    if was:
        r.set(**{CDR_STATE_FIELD: was}); r.commit()
    r.set(**{RESTART_FIELD: 1 - r.get(RESTART_FIELD)}); r.commit()
    log(f'CDR lock source {rev}: {FREQ_SOURCE_VALUES[code]} ({code}), CDR state {was}, frequency loop restarted')
    return dict(revision=rev, freq_source=code, freq_source_name=FREQ_SOURCE_VALUES[code], cdr_state=was)


def observe_cdr_lock(r, board, rev, expect_hz=None, tol=0.01, log=print):
    """Check the recovered clock on CLK_OBS 14. Without a target, ok indicates a positive, finite frequency reading.
    With expect_hz, raise CdrLockError if the reading is invalid or outside tolerance. Report the raw analog LOCK
    on DBG_OBS 48 as telemetry when the board provides dbg_obs0()."""
    if rev not in REVISIONS:
        raise ValueError(f'revision {rev!r}: expected one of {REVISIONS}')
    select_clk_obs(r, CLK_OBS_CDR, CLK_OBS_MIN_DIV)
    out = dict(revision=rev, source=CLK_OBS_CDR, divider_log2=r.get(CLK_OBS_DIV_FIELD), hz=None, lock_level=None)
    pad_hz = board.clk_obs_hz() if hasattr(board, 'clk_obs_hz') else None
    if pad_hz is not None:
        out['hz'] = pad_hz * (1 << out['divider_log2'])
    sel = r.get(DBG_OBS_FIELD)
    if hasattr(board, 'dbg_obs0'):
        r.set(**{DBG_OBS_FIELD: DBG_OBS_PLL_CDR_LOCK}); r.commit()
        out['lock_level'] = board.dbg_obs0()
        r.set(**{DBG_OBS_FIELD: sel}); r.commit()
    hz = out['hz']
    failure = None
    if hz is None:
        failure = 'measurement unavailable'
    elif hz == 0:
        failure = 'clock stopped'
    elif hz < 0 or not math.isfinite(hz):
        failure = 'invalid frequency'
    elif expect_hz is not None and not (abs(hz / expect_hz - 1) <= tol):
        failure = 'frequency outside tolerance'
    out['ok'] = failure is None
    reading = 'no reading' if hz is None else f'{hz} Hz'
    verdict = 'ok' if out['ok'] else f'FAIL ({failure})'
    log(f'CDR on CLK_OBS {CLK_OBS_CDR}: {reading}, DBG_OBS {DBG_OBS_PLL_CDR_LOCK} = {out["lock_level"]} -> {verdict}')
    if expect_hz is not None and failure is not None:
        raise CdrLockError(f'CLK_OBS {CLK_OBS_CDR}: {hz} Hz, expected {expect_hz} within {tol:.0%}')
    return out


def _wait_wired_fll(r, board, poll_us, timeout_us):
    """Toggle `wrx.loop.restart` and poll `status.wired.rx_flags` one poll_us later (clearing stale fll_done)."""
    r.set(**{RESTART_FIELD: 1 - r.get(RESTART_FIELD)}); r.commit()
    waited = 0
    while True:
        board.wait_us(poll_us)
        waited += poll_us
        flags = r.status(RX_FLAGS_STATUS)
        if flags >> FLL_LOST_BIT & 1:
            return dict(fll_done=False, fll_lost=True, waited_us=waited)
        if flags >> FLL_DONE_BIT & 1:
            return dict(fll_done=True, fll_lost=False, waited_us=waited)
        if waited >= timeout_us:
            return dict(fll_done=False, fll_lost=False, waited_us=waited)


def _measure_ring_c_hz(r, board, f_ref, window_code):
    """Measure `ring_c` VCO Hz from `freq_count_a` on `cdr_ring_fbck` (`count * f_ref / window * modulus`)."""
    window = FCA_WINDOW_VALUES[window_code]
    modulus = RING_C_MODULUS_VALUES[r.get(RING_C_MODULUS_FIELD)]
    prev_src, prev_win = r.get(FCA_SOURCE_FIELD), r.get(FCA_WINDOW_FIELD)
    if prev_src != 0:
        r.set(**{FCA_SOURCE_FIELD: 0}); r.commit()
    r.set(**{FCA_SOURCE_FIELD: FCA_CDR_FBCK, FCA_WINDOW_FIELD: window_code}); r.commit()
    board.wait_us(math.ceil(3.2 * window / f_ref * 1e6))
    count = r.status(FCA_COUNT_STATUS)
    r.set(**{FCA_SOURCE_FIELD: 0}); r.commit()
    if prev_src != 0:
        r.set(**{FCA_SOURCE_FIELD: prev_src, FCA_WINDOW_FIELD: prev_win}); r.commit()
    return count * f_ref / window * modulus


def select_cdr_band(r, board, target_hz, f_ref, *, window_code=1, tol=0.01,
                    vctrl_margin=CDR_VCTRL_MARGIN_V, settle_us=20, poll_us=50, timeout_us=5000, log=print):
    """Choose and verify `ring_c.config.band` across chips, modes and corners:
    - `pt_rf` (always line-PLL / `host_follow`: `pfd_mode` = 1, `HOLD` = 0; `ring_l` `D-HF` host-follow likewise keeps
      `ring_l.config.band` = 1) and any `ring_c.config.line_pll` = 1 configuration use `band` = 1 at FF, TT and SS.
    - `pt_wired` high-rate CDR (`target_hz` > 625 MHz, 3.0-3.24 Gb/s) uses `band` = 1 at FF, TT and SS (`band` = 1
      already locks above `pt_vfloor`'s 1.16 V knee while `band` = 0 halves ring tail current and lacks ceiling).
    - `pt_wired` data CDR at `target_hz` <= 625 MHz (`line_pll` = 0, `HOLD` = 1) tries `band` = 0 first during FLL
      pre-lock, checks both the `freq_count_a` `cdr_ring_fbck` counter and `VREG - VCTRL >= vctrl_margin` (0.40 V, read
      on ATB1 code 41 vs code 6 / 9 while parked in `cdr.state` = warm so DBG-04 (4) is respected), keeps `band` = 0
      when both pass (TT and FF), and falls back to `band` = 1 when `band` = 0 saturates VCO ceiling or VCTRL headroom
      (SS). Raises `CdrLockError` if the selected band still misses `target_hz`."""
    if isinstance(target_hz, bool) or not isinstance(target_hz, (int, float)) or not math.isfinite(target_hz) or target_hz <= 0:
        raise ValueError(f'target_hz {target_hz!r}: expected positive finite Hz')
    if isinstance(f_ref, bool) or not isinstance(f_ref, (int, float)) or not math.isfinite(f_ref) or f_ref <= 0:
        raise ValueError(f'f_ref {f_ref!r}: expected positive finite Hz')
    if isinstance(window_code, bool) or not isinstance(window_code, int) or not (0 <= window_code < len(FCA_WINDOW_VALUES)):
        raise ValueError(f'window_code {window_code!r}: expected 0..{len(FCA_WINDOW_VALUES) - 1}')
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not math.isfinite(tol) or tol <= 0:
        raise ValueError(f'tol {tol!r}: expected positive finite fraction')
    if isinstance(vctrl_margin, bool) or not isinstance(vctrl_margin, (int, float)) or not math.isfinite(vctrl_margin) or vctrl_margin < 0:
        raise ValueError(f'vctrl_margin {vctrl_margin!r}: expected non-negative finite Volts')
    if not r.get(ISLAND_FIELD['pll']):
        raise BringupError(f'{ISLAND_FIELD["pll"]} = 0 on pt_{r.chip}: power the pll island before selecting {RING_C_BAND_FIELD}')

    line_pll = (r.chip == 'rf') or bool(r.get(RING_C_LINE_PLL_FIELD))
    if line_pll:
        was_line = r.get(RING_C_LINE_PLL_FIELD)
        was_cdr = r.get(CDR_STATE_FIELD)
        was_host = r.get(HOST_CLK_FIELD)
        was_conv = r.get(CONV_SAMPLE_FIELD) if r.chip == 'rf' else 0
        dropped = {}
        if r.get(RING_C_BAND_FIELD) != 1:
            if was_host == HOST_CLK_HOST_FOLLOW:
                dropped[HOST_CLK_FIELD] = 0
            if r.chip == 'rf' and was_conv == CONV_SAMPLE_HOST_FOLLOW:
                dropped[CONV_SAMPLE_FIELD] = 0
            if dropped:
                r.set(**dropped); r.commit()
            if r.get(RING_C_LINE_PLL_FIELD) or r.get(CDR_STATE_FIELD):
                r.set(**{RING_C_LINE_PLL_FIELD: 0, CDR_STATE_FIELD: 0}); r.commit()
            r.set(**{RING_C_BAND_FIELD: 1}); r.commit()
        if not r.get(RING_C_LINE_PLL_FIELD):
            r.set(**{RING_C_LINE_PLL_FIELD: 1}); r.commit()
        board.wait_us(settle_us)
        hz = _measure_ring_c_hz(r, board, f_ref, window_code)
        if was_line:
            if dropped:
                restore = {k: (was_host if k == HOST_CLK_FIELD else was_conv) for k in dropped}
                r.set(**restore); r.commit()
            if r.get(CDR_STATE_FIELD) != was_cdr:
                r.set(**{CDR_STATE_FIELD: was_cdr}); r.commit()
        else:
            r.set(**{RING_C_LINE_PLL_FIELD: 0, CDR_STATE_FIELD: was_cdr}); r.commit()
        freq_ok = math.isfinite(hz) and hz > 0 and (abs(hz / target_hz - 1) <= tol)
        trial = dict(band=1, hz=hz, freq_ok=freq_ok, vctrl=None, vreg=None, vctrl_margin=None, margin_ok=True, ok=freq_ok)
        log(f'CDR band (pt_{r.chip} line_pll): band 1 -> {hz / 1e6:.2f} MHz (target {target_hz / 1e6:.2f} MHz) '
            f'{"ok" if freq_ok else "FAIL"}')
        if not freq_ok:
            raise CdrLockError(f'{RING_C_BAND_FIELD} = 1 (line_pll): {hz} Hz, expected {target_hz} within {tol:.0%}')
        return dict(chip=r.chip, mode='line_pll', band=1, target_hz=target_hz, hz=hz,
                    vctrl=None, vreg=None, vctrl_margin=None, tried=[trial], fallback=False)

    was_cdr = r.get(CDR_STATE_FIELD)
    was_atb1 = r.get(ATB1_FIELD)
    if was_atb1 in ATB1_UNBUFFERED_WIRED:
        deselect_atb1(r)
    mode = 'high_rate_cdr' if target_hz > CDR_BAND0_MAX_HZ else 'data_cdr'
    candidates = (1,) if target_hz > CDR_BAND0_MAX_HZ else (0, 1)
    has_atb = hasattr(board, 'atb_read')
    tried = []
    chosen = None

    for band in candidates:
        if r.get(CDR_STATE_FIELD):
            r.set(**{CDR_STATE_FIELD: 0}); r.commit()
        r.set(**{RING_C_BAND_FIELD: band}); r.commit()
        r.set(**{CDR_STATE_FIELD: CDR_ACTIVE}); r.commit()
        fll = _wait_wired_fll(r, board, poll_us, timeout_us)
        hz = _measure_ring_c_hz(r, board, f_ref, window_code)
        freq_ok = fll['fll_done'] and (not fll['fll_lost']) and math.isfinite(hz) and hz > 0 and (abs(hz / target_hz - 1) <= tol)
        vctrl = vreg = margin = None
        margin_ok = True
        if has_atb:
            r.set(**{CDR_STATE_FIELD: CDR_WARM}); r.commit()
            vreg = read_atb1(r, board, ATB1_PLL_RAIL) if r.get(PLLVREG_RX_BYPASS_FIELD) else read_vreg_tx(r, board)
            vctrl = read_atb1(r, board, ATB1_CDR_VCTRL)
            if vreg is not None and vctrl is not None and math.isfinite(vreg) and math.isfinite(vctrl):
                margin = vreg - vctrl
                margin_ok = margin >= vctrl_margin
            else:
                margin_ok = False
        ok = freq_ok and margin_ok
        trial = dict(band=band, fll_done=fll['fll_done'], fll_lost=fll['fll_lost'], waited_us=fll['waited_us'],
                     hz=hz, freq_ok=freq_ok, vctrl=vctrl, vreg=vreg, vctrl_margin=margin, margin_ok=margin_ok, ok=ok)
        tried.append(trial)
        v_txt = '' if margin is None else f', VCTRL {vctrl:.3f} V / VREG {vreg:.3f} V (margin {margin:.3f} V)'
        log(f'CDR band trial (pt_{r.chip} {mode}): band {band} -> {hz / 1e6:.2f} MHz{v_txt} {"ok" if ok else "fallback"}')
        if ok:
            chosen = trial
            break

    if chosen is None:
        if r.get(CDR_STATE_FIELD):
            r.set(**{CDR_STATE_FIELD: 0}); r.commit()
        if r.get(RING_C_BAND_FIELD) != 1:
            r.set(**{RING_C_BAND_FIELD: 1}); r.commit()
        last = tried[-1]
        v_err = '' if last['vctrl_margin'] is None else f', VCTRL margin {last["vctrl_margin"]:.3f} V < {vctrl_margin:.2f} V'
        raise CdrLockError(f'{RING_C_BAND_FIELD}: failed at target {target_hz} Hz (band {last["band"]} read {last["hz"]} Hz'
                           f', fll_done={last["fll_done"]}, fll_lost={last["fll_lost"]}{v_err})')

    if was_cdr == CDR_ACTIVE:
        if r.get(CDR_STATE_FIELD) != CDR_ACTIVE:
            r.set(**{CDR_STATE_FIELD: CDR_ACTIVE}); r.commit()
            relock = _wait_wired_fll(r, board, poll_us, timeout_us)
            if not relock['fll_done'] or relock['fll_lost']:
                raise CdrLockError(f'{RING_C_BAND_FIELD} = {chosen["band"]}: FLL did not re-lock after ATB1 VCTRL check')
        if was_atb1 and was_atb1 not in ATB1_UNBUFFERED_WIRED:
            select_atb1(r, was_atb1)
    else:
        if r.get(CDR_STATE_FIELD) != was_cdr:
            r.set(**{CDR_STATE_FIELD: was_cdr}); r.commit()
        if was_atb1:
            select_atb1(r, was_atb1)

    return dict(chip=r.chip, mode=mode, band=chosen['band'], target_hz=target_hz, hz=chosen['hz'],
                vctrl=chosen['vctrl'], vreg=chosen['vreg'], vctrl_margin=chosen['vctrl_margin'],
                tried=tried, fallback=len(tried) > 1)


def find_toggle_point(program, measure, lo=0, hi=None, coarse=256, fine=4096, width=4, tol=0.1):
    """2-phase search for the trim code at which a sampler reads 1 half of the time. `program(code)` writes the trim,
    `measure(samples)` returns the density of 1s over `samples` captured symbols. Phase 1 (binary): the density is
    monotonic in the code, so the sign of density - 0.5 halves [lo, hi] until one code separates the two sides. Phase 2
    (linear): the codes within +- width of that bracket are measured with more samples, fitted with a least-squares line
    and the line solved for 0.5; the fit is verified at the chosen code. Returns code, density, bracket, slope, measures."""
    hi = TRIM_CODES - 1 if hi is None else hi
    n = [0]

    def at(code, samples):
        program(code)
        n[0] += 1
        return measure(samples)

    f_lo, f_hi = at(lo, coarse), at(hi, coarse)
    if abs(f_lo - 0.5) <= tol and abs(f_hi - 0.5) <= tol:
        raise CalibrationError(f'sampler shows no trim sensitivity: density {f_lo:.3f} at code {lo} and {f_hi:.3f} '
                               f'at code {hi}')
    if abs(f_lo - 0.5) <= tol:
        return dict(code=lo, density=f_lo, bracket=(lo, lo), slope=None, phase1_measures=2, phase2_measures=0,
                    phase='binary')
    if abs(f_hi - 0.5) <= tol:
        return dict(code=hi, density=f_hi, bracket=(hi, hi), slope=None, phase1_measures=2, phase2_measures=0,
                    phase='binary')
    if (f_lo < 0.5) == (f_hi < 0.5):
        raise CalibrationError(f'sampler offset outside the trim range: density {f_lo:.3f} at code {lo} and '
                               f'{f_hi:.3f} at code {hi}')
    rising = f_hi > f_lo
    a, b = lo, hi
    while b - a > 1:
        m = (a + b) // 2
        f = at(m, coarse)
        if (f < 0.5) == rising:
            a = m
        else:
            b = m
    centre = (a + b) // 2
    span = sorted(set(max(lo, min(centre + d, hi)) for d in range(-width, width + 1)))
    pts = [(c, at(c, fine)) for c in span]
    n_pts = len(pts)
    mx = sum(c for c, _ in pts) / n_pts
    my = sum(f for _, f in pts) / n_pts
    sxx = sum((c - mx) ** 2 for c, _ in pts)
    sxy = sum((c - mx) * (f - my) for c, f in pts)
    slope = sxy / sxx if sxx else 0.0
    if abs(slope) < 1e-4:
        raise CalibrationError(f'sampler shows no trim sensitivity near code {centre} (slope {slope:.2e} per code)')
    code = int(round((0.5 - (my - slope * mx)) / slope))
    code = max(span[0], min(span[-1], code))
    density = at(code, fine)
    if abs(density - 0.5) > tol:
        raise CalibrationError(f'sampler toggle point not reached: density {density:.3f} at code {code} (tolerance {tol})')
    return dict(code=code, density=density, bracket=(a, b), slope=slope, phase1_measures=n[0] - n_pts - 1,
                phase2_measures=n_pts + 1, phase='linear')


def calibrate_samplers(r, board, samplers=SAMPLERS, coarse=256, fine=4096, settle_us=5, log=print):
    """WRX-01 / WRX-03: trim each of D0..3 and E0..3 independently at the operating common mode. The slicer is on with
    its input quiet at the CTLE common mode; `board.slicer_density(kind, k, samples)` returns the density of 1s of that
    sampler over the last `samples` captured symbols. Trims are direct live fields: no commit. Returns {sampler: result}."""
    if r.chip != 'wired':
        raise ValueError(f'slicer.offset.trim_* are pt_wired fields (pt_{r.chip} has no slicer)')
    out = {}
    for kind, k in samplers:
        field = TRIM_FIELD[(kind, k)]

        def program(code, field=field):
            r.set(**{field: code}); board.wait_us(settle_us)

        def measure(samples, kind=kind, k=k):
            return board.slicer_density(kind, k, samples)

        x = find_toggle_point(program, measure, coarse=coarse, fine=fine)
        x.update(kind=kind, k=k, field=field)
        out[(kind, k)] = x
        log(f'slicer {kind.upper()}{k}: trim code {x["code"]} (bracket {x["bracket"]}), density {x["density"]:.3f}')
    return out


def center_cdr_votes(r, board, tol=0.1, settle_us=20, log=print):
    """WRX-01: null the pt_cdr r13 idle (zero-vote) drift with the OTA offset trim `cdr.ac3.otr` (magnitude otr[4:0], sign
    bit 5; 1/8 vote LSB, per-die calibration). The CDR runs with a quiet input; `board.cdr_idle_vote()` returns the
    signed mean vote in votes (+ = UP dominant). The trim is `update: stopped`, so every trial stops the CDR, programs,
    commits and re-activates it. The drift at code 0 picks the sign, a binary search over the magnitude picks the code.
    A magnitude beyond about code 12 is flagged: the trim compresses the vote gain (analog/wired_rx/README.md pt_cdr)."""
    was = r.get(CDR_STATE_FIELD)
    drift, n_meas = {}, [0]

    def trial(code):
        r.set(**{CDR_STATE_FIELD: 0}); r.commit()
        r.set(**{OTR_FIELD: code}); r.commit()
        r.set(**{CDR_STATE_FIELD: CDR_ACTIVE}); r.commit()
        board.wait_us(settle_us)
        drift[code & OTR_MAX] = board.cdr_idle_vote()
        n_meas[0] += 1
        return drift[code & OTR_MAX]

    def leave(code):
        r.set(**{CDR_STATE_FIELD: 0}); r.commit()
        r.set(**{OTR_FIELD: code}); r.commit()
        if was:
            r.set(**{CDR_STATE_FIELD: was}); r.commit()

    d0 = trial(0)
    try:
        if abs(d0) <= tol:
            mag, sign = 0, 0
        else:
            d_a, d_b = trial(2), trial(OTR_SIGN | 2)
            if d_a == d0 and d_b == d0:
                raise CalibrationError(f'{OTR_FIELD} has no effect on the idle drift ({d0:+.3f} votes at codes 0, '
                                       f'2 and {OTR_SIGN | 2})')

            def nearer_zero(d):                # sort key: smaller magnitude first, a zero crossing before none
                return abs(d), (d > 0) == (d0 > 0)

            sign = OTR_SIGN if nearer_zero(d_b) < nearer_zero(d_a) else 0
            for candidate in (sign, sign ^ OTR_SIGN):
                d_hi = trial(candidate | OTR_MAX)
                if abs(d_hi) <= tol or (d_hi > 0) != (d0 > 0):
                    sign = candidate
                    break
            else:
                raise CalibrationError(f'idle drift {d0:+.3f} votes not nulled at {OTR_FIELD} magnitude {OTR_MAX} '
                                       f'({d_hi:+.3f}): trim range exhausted')
            drift.clear(); drift.update({0: d0, OTR_MAX: d_hi})
            a, b = 0, OTR_MAX
            while b - a > 1:
                m = (a + b) // 2
                d = trial(sign | m)
                if (d > 0) == (d0 > 0) and abs(d) > tol:
                    a = m
                else:
                    b = m
            mag = min((a, b), key=lambda m: abs(drift[m]))
            if abs(drift[mag]) > tol:
                raise CalibrationError(f'idle drift {d0:+.3f} votes not nulled within {tol}: best {drift[mag]:+.3f} at '
                                       f'{OTR_FIELD} magnitude {mag}: trim range exhausted')
    except CalibrationError:
        leave(0)
        raise
    best = (sign | mag) if mag else 0
    leave(best)
    d_best = drift[mag]
    out = dict(otr=best, magnitude=mag, sign=best >> OTR_MAG_BITS, drift_votes=d_best, untrimmed_drift_votes=d0,
               flagged=mag > OTR_FLAG_CODE, measures=n_meas[0], tol=tol)
    log(f'pt_cdr offset trim: code {mag} sign {out["sign"]} (otr 0x{best:02X}), idle drift {d0:+.3f} -> {d_best:+.3f} votes'
        f'{"  FLAGGED: vote gain compressed" if out["flagged"] else ""}')
    return out


def fll_handover_ppm(r, nominal_target=None):
    """FLL hand-over residual in ppm (+ = ring fast): `status.wired.rx_fll_error` is the last accepted count - target,
    relative to the nominal `debug.freq_count_b.target` the line rate asks for."""
    target = r.get(FCB_TARGET_FIELD)
    nominal = target if nominal_target is None else nominal_target
    return (signed(r.status(FLL_ERROR_STATUS), STATUS[FLL_ERROR_STATUS]['bits']) + target - nominal) / nominal * 1e6


def aim_slow_handover(r, board, ppm=-1500.0, poll_us=50, timeout_us=5000, log=print):
    """WRX-01 bring-up rule: aim the FLL hand-over slow, inside [-3000, 0] ppm. The FLL steers the ring until count -
    target is within its tolerance, so `debug.freq_count_b.target` biased by `ppm` from the nominal target hands over
    with the ring slow by `ppm`; the nearest count that stays strictly slow is used (never the fast side).
    `wrx.loop.restart` re-runs the loop; the restart clears fll_done asynchronously, so the flags are first read one
    poll after it. Waits for fll_done, then verifies the residual read back from the chip; a window too coarse to
    resolve the aim raises: use a longer counter window."""
    nominal = r.get(FCB_TARGET_FIELD)
    if not HANDOVER_PPM[0] <= ppm <= HANDOVER_PPM[1]:
        raise HandoverError(f'FLL hand-over aim {ppm:+.0f} ppm outside {HANDOVER_PPM}: WRX-01 aims the hand-over slow '
                            f'(the loop diverges from +3200 ppm)')
    if ppm >= 0:
        raise HandoverError(f'FLL hand-over aim {ppm:+.0f} ppm is not strictly slow: 0 ppm is the edge of the window and '
                            f'is never aimed; use a negative ppm (the ring must stay slow, WRX-01)')
    exact = nominal * (1 + ppm / 1e6)
    candidates = sorted(c for c in {math.floor(exact), math.ceil(exact)} if 1 <= c <= nominal - 1)
    if not candidates:
        raise HandoverError(f'nominal target {nominal} counts cannot express {ppm:+.0f} ppm: use a longer counter window')
    biased = min(candidates, key=lambda c: (abs(c - exact), -c))
    r.set(**{FCB_TARGET_FIELD: biased}); r.commit()
    r.set(**{RESTART_FIELD: 1 - r.get(RESTART_FIELD)}); r.commit()
    waited = 0
    while True:
        board.wait_us(poll_us)
        waited += poll_us
        flags = r.status(RX_FLAGS_STATUS)
        if flags >> FLL_LOST_BIT & 1:
            raise HandoverError(f'FLL lost after the restart (rx_fll_error {r.status(FLL_ERROR_STATUS)}): ring not locked')
        if flags >> FLL_DONE_BIT & 1:
            break
        if waited >= timeout_us:
            raise HandoverError(f'FLL not done after {waited} us (target {biased}, nominal {nominal})')
    got = fll_handover_ppm(r, nominal)
    if not HANDOVER_PPM[0] <= got <= HANDOVER_PPM[1]:
        raise HandoverError(f'FLL handed over at {got:+.0f} ppm (target {biased}, nominal {nominal}), outside '
                            f'{HANDOVER_PPM}: aim lower, or use a longer counter window')
    log(f'FLL hand-over {got:+.0f} ppm (target {biased} of nominal {nominal}, aimed {ppm:+.0f} ppm) after {waited} us')
    return dict(nominal_target=nominal, target=biased, aimed_ppm=ppm, ppm=got, waited_us=waited)
