// D2H is the frequency reference in every mode. capture_clk and forward_clk
// are +90 and +180 degrees (+270 for SDR output) from its forwarded clock. In DDR
// this launches H2D data half a UI ahead of each H2D sampling edge.
`default_nettype none
module fpga_host_phy (
    input  wire rst_n, capture_clk, forward_clk, forward_en,
    input  wire [1:0] mode,      // stopped-only: 0 DDR, 1/2 SDR
    input  wire [9:0] d2h,
    output wire [9:0] h2d,
    output wire h2d_clk, quad_clk,
    input  wire [39:0] tx_quad,
    output reg  [39:0] rx_quad
);
    wire ddr = mode == 0;
    reg [1:0] phase;
    // Registered /2 in DDR, /4 in SDR.
`ifdef FPGA_XILINX7
    BUFG quad_buffer(.I(phase[1]), .O(quad_clk));
`else
    assign quad_clk = phase[1];
`endif
    always @(posedge capture_clk or negedge rst_n)
        if (!rst_n) phase <= 0;
        else phase <= phase + (ddr ? 2'd2 : 2'd1);

    // No mode/rate mux in the forwarded clock path. Synchronize the run
    // request, then change the gate while low. Stop before MMCM reconfiguration.
    (* ASYNC_REG = "TRUE" *) reg [1:0] en_sync;
    reg drive = 1'b0;
    always @(posedge forward_clk or negedge rst_n)
        if (!rst_n) en_sync <= 0;
        else en_sync <= {en_sync[0],forward_en};
    always @(negedge forward_clk) drive <= en_sync[1];
`ifdef FPGA_XILINX7
    ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) clock_pad
        (.C(forward_clk), .CE(1'b1), .D1(drive), .D2(1'b0),
         .R(1'b0), .S(1'b0), .Q(h2d_clk));
`else
    assign h2d_clk = forward_clk & drive;
`endif

    reg [29:0] tail;
    wire [9:0] first = phase == 0 ? tx_quad[9:0] : tail[9:0];
    wire [9:0] second = phase == 0 ? tx_quad[19:10] : tail[19:10];
    wire [9:0] late = ddr ? second : first;
    always @(posedge capture_clk) begin
        if (phase == 0)
            tail <= ddr ? {10'd0,tx_quad[39:20]} : tx_quad[39:10];
        else tail <= {10'd0,tail[29:10]};
    end

    wire [9:0] rise_word, fall_word;
`ifdef FPGA_XILINX7
    genvar lane;
    for (lane=0; lane<10; lane=lane+1) begin : io
        IDDR #(.DDR_CLK_EDGE("OPPOSITE_EDGE")) capture
            (.C(capture_clk), .CE(1'b1), .D(d2h[lane]), .R(1'b0), .S(1'b0),
             .Q1(rise_word[lane]), .Q2(fall_word[lane]));
        ODDR #(.DDR_CLK_EDGE("SAME_EDGE")) launch
            (.C(capture_clk), .CE(1'b1), .D1(first[lane]), .D2(late[lane]),
             .R(1'b0), .S(1'b0), .Q(h2d[lane]));
    end
`else
    // Portable single-edge flops. Consecutive prefixes cancel at the pins
    // just as in the die's DDR launch. IDDR/ODDR above are the 7-series IOBs.
    reg [9:0] r, f, pos_prefix, neg_prefix, next_neg;
    always @(posedge capture_clk) r <= d2h;
    always @(negedge capture_clk) f <= d2h;
    assign rise_word = r;
    assign fall_word = f;
    always @(posedge capture_clk or negedge rst_n)
        if (!rst_n) begin pos_prefix <= 0; next_neg <= 0; end
        else begin
            pos_prefix <= first ^ neg_prefix;
            next_neg <= first ^ late ^ neg_prefix;
        end
    always @(negedge capture_clk or negedge rst_n)
        if (!rst_n) neg_prefix <= 0;
        else neg_prefix <= next_neg;
    assign h2d = pos_prefix ^ neg_prefix;
`endif

    // The pin word is already decoded. Assemble on the edge that lowers
    // quad_clk so that rx_quad is stable at the framer's next rising edge.
    reg [29:0] history;
    always @(posedge capture_clk) begin
        if (ddr) history <= {10'd0,fall_word,rise_word};
        else history <= {rise_word,history[29:10]};
        if (phase[1] && (ddr || phase[0]))
            rx_quad <= ddr ? {fall_word,rise_word,history[19:0]} : {rise_word,history};
    end
endmodule
`default_nettype wire
