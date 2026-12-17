# FPGA host-link reference

Connect `fpga_host_phy.tx_quad` and `.rx_quad` to the same-named ports on
`fpga_quad_framer`. The PHY supplies the framer's `clk` from `quad_clk`.
Each quad holds four chronological 10-bit pin words, earliest in bits 9–0.
The die's XOR prefixes cancel at its DDR outputs. Both endpoints see the
original words on the pins. [Chip transport format](../../spec/streaming-transport-v2.md)

## Clocks and startup

The FPGA follows the die's D2H clock in both directions. The Artix-7
template places an IDELAYE2 on each input lane and uses two MMCM outputs.
Connect `delayed_d2h`, `capture_clk` and `forward_clk` to the PHY. Define
`FPGA_XILINX7` to map the ten data lanes to IDDR/ODDR and the forwarded H2D
clock to its own ODDR. The capture phase is +90° from D2H. The H2D clock
samples halfway through each launched DDR or SDR word.

| Chip mode / rate | D2H pin clock | MMCM period (ns) / MULT | H2D phase from D2H |
| --- | ---: | ---: | ---: |
| DDR 0, full | 156.25 MHz | 6.4 / 6 | +180° |
| DDR 0, div2 | 78.125 MHz | 12.8 / 12 | +180° |
| DDR 0, div4 | 39.0625 MHz | 25.6 / 24 | +180° |
| SDR 1, div2 | 156.25 MHz | 6.4 / 6 | +270° |
| SDR 2, div4 | 78.125 MHz | 12.8 / 12 | +270° |

1. Set rate, mode and payload owner with transport stopped. Start the die's
   forwarded clock with its framers held in reset. Set the wrapper parameters
   to the chosen row (`SDR=1` for either SDR row), or load the corresponding
   clock profile through the exposed MMCM DRP using a board controller.
2. Calibrate IDELAYCTRL with the 200 MHz board reference. Load the ten
   5-bit tap values on that reference clock. Wait for `locked` and
   `delay_ready`, then release the PHY reset synchronously and assert
   `forward_en`. Allow the chip H2D FIFO and its synchronizers to start.
3. Arm both frame receivers before their peer's one-shot training prefix.
   Release frame resets synchronously to their quad clocks. To change rates,
   drop `forward_en` and allow at least three old forward clock cycles to
   park H2D low. Stop D2H, reset the gearboxes and framers, then repeat.

The bench models the MMCM phases as delays. Board bring-up requires pin and
generated-clock constraints, per-lane tap calibration and measured timing
margin. [Board connection plan](../../spec/fpga-connection-plan.md)

## Payload interface

- Present a first-word-fall-through FIFO head on `tx_data`, its available
  complete quads (0–63) on `tx_quads`, and advance on `tx_pop`. Drain every
  `rx_valid` quad. Add FIFOs at application clock crossings. The shared chip
  TX engine reserves up to 59 words per 64-word frame and preserves residual
  words across frames.
- Wired ownership carries raw bits, four 8b/10b code groups per quad, or the
  chip line coder's packed symbol stream, according to chip configuration.
  For threshold updates, hold `tx_opcode` at 5 (A) or 6 (B) with the 8-bit
  DAC code on `tx_argument`. The encoder samples the command once per frame.
  A held command repeats. Use zero for both fields when idle.
- For CDR bypass, connect a **contiguous single-lane** raw 4× sample stream
  to `fpga_cdr_4x.samples` and `rx_valid` to `valid`. It acquires on a
  transition and samples two ticks later, retaining phase between quads.
  Consume `bits[k]` for each asserted `bit_valid[k]` in increasing index order.
- For RF ownership, `fpga_iq10_pack` and `fpga_iq10_unpack` convert signed
  I/Q pairs to the die's native `MODE8=0` stream. I occupies bits 11–2
  and Q bits 23–14 of each 24-bit pair. Pairs can straddle quad and frame
  boundaries. [RF macro contract](../../integration/macro-contract.md)
- The FPGA receiver checks training, sequence, tag, counts, owner, status
  and guard. It corrects single-bit D2H header errors and latches `fault`
  on an uncorrectable header or invalid frame. Retrain after a fault.
  `frame_valid` qualifies `corrected`, `rx_opcode`, `rx_argument` and the RF
  gain-status `rx_gap`. The die's H2D receiver retains its detection-only policy.

## Reproduce the checks

From this directory, run `./verify.sh sim` and `./verify.sh synth`.
The pin-level bench sends 1,027 quads through H2D, queues the chip's
decoded output and echoes it over D2H. Each direction has its own scoreboard.
Error injection occurs on the chip transmit side before its physical gearbox.
These commands reproduce the full-rate single-bit case and the generic framer smoke check.

```bash
iverilog -g2012 -s tb_fpga_to_pt_host_link -o /tmp/host-link.vvp \
  tb_fpga_to_pt_host_link.sv fpga_host_phy.sv fpga_quad_framer.sv \
  ../../rtl/pt_{host_link,quad_link,dense_header,cells,fifo,pattern}.sv
vvp /tmp/host-link.vvp +MODE=0 +RATE=0 +IQ=1 +DAMAGE=1
yosys -p 'read_verilog -sv fpga_quad_framer.sv ../../rtl/pt_quad_link.sv ../../rtl/pt_dense_header.sv; synth -top fpga_quad_framer; check -assert; select -assert-none t:$dlatch t:$_DLATCH*'
```

[Simulation transcript](simulation.txt) includes all clock profiles, stopped
rate changes, four training rotations, exhaustive single- and double-bit
header faults, signed sample packing and both directions of CDR phase drift.
[Synthesis transcript](synthesis.txt) records each structural check and latch
selection count. The XC7 checks also assert the primitive counts with the
vendor cells black-boxed. Yosys reports real-valued primitive parameters as strings.
