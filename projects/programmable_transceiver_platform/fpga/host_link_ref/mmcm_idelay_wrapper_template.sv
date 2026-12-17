// Artix-7 board wrapper. Frequency profiles, reset sequence and tap loading
// are described in README.md. Instantiate beside fpga_host_phy with
// FPGA_XILINX7 defined. Pin locations and timing constraints are board-specific.
`default_nettype none
module mmcm_idelay_wrapper_template #(
    parameter real D2H_PERIOD_NS = 6.4,
    parameter integer MULT = 6,
    parameter integer SDR = 0
) (
    input wire d2h_clk, mmcm_reset,
    input wire ref_200mhz, delay_reset, tap_load,
    input wire [49:0] lane_taps,
    input wire [9:0] d2h,
    output wire [9:0] delayed_d2h,
    output wire capture_clk, forward_clk, locked, delay_ready,
    // Optional DRP from the board clock controller, using a free-running clock.
    input wire dclk, den, dwe,
    input wire [6:0] daddr,
    input wire [15:0] di,
    output wire [15:0] dout,
    output wire drdy
);
    wire feedback, feedback_buf, capture_raw, forward_raw;
    MMCME2_ADV #(
        .CLKIN1_PERIOD(D2H_PERIOD_NS), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT_F(1.0*MULT),
        .CLKOUT0_DIVIDE_F(1.0*MULT), .CLKOUT0_PHASE(90.0),
        .CLKOUT1_DIVIDE(MULT), .CLKOUT1_PHASE(SDR ? 270.0 : 180.0)
    ) mmcm (
        .CLKIN1(d2h_clk), .CLKIN2(1'b0), .CLKINSEL(1'b1),
        .CLKFBOUT(feedback), .CLKFBIN(feedback_buf), .CLKOUT0(capture_raw),
        .CLKOUT1(forward_raw), .LOCKED(locked), .RST(mmcm_reset), .PWRDWN(1'b0),
        .DCLK(dclk), .DEN(den), .DWE(dwe), .DADDR(daddr), .DI(di), .DO(dout), .DRDY(drdy),
        .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0)
    );
    BUFG fb(.I(feedback), .O(feedback_buf));
    BUFG capture(.I(capture_raw), .O(capture_clk));
    BUFG forward_buffer(.I(forward_raw), .O(forward_clk));

    (* IODELAY_GROUP = "host_rx" *) IDELAYCTRL calibration
        (.REFCLK(ref_200mhz), .RST(delay_reset), .RDY(delay_ready));
    genvar lane;
    for (lane=0; lane<10; lane=lane+1) begin : deskew
        (* IODELAY_GROUP = "host_rx" *)
        IDELAYE2 #(.DELAY_SRC("IDATAIN"), .IDELAY_TYPE("VAR_LOAD"),
                   .REFCLK_FREQUENCY(200.0), .SIGNAL_PATTERN("DATA")) delay_line (
            .IDATAIN(d2h[lane]), .DATAOUT(delayed_d2h[lane]), .C(ref_200mhz),
            .CNTVALUEIN(lane_taps[5*lane +: 5]), .LD(tap_load),
            .CE(1'b0), .INC(1'b0), .DATAIN(1'b0), .CINVCTRL(1'b0),
            .LDPIPEEN(1'b0), .REGRST(1'b0)
        );
    end
endmodule
`default_nettype wire
