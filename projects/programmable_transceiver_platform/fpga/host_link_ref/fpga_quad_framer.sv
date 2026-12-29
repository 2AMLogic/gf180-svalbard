// The encoder and word collector are shared with the chip. The D2H
// receiver has its own SECDED correction policy and RF gain-status format.
`default_nettype none
module fpga_quad_framer (
    input wire clk, tx_rst_n, rx_rst_n, payload_iq,
    input wire [39:0] tx_data,      // FWFT FIFO, oldest word in [9:0]
    input wire [5:0] tx_quads,      // number of complete quads available
    output wire tx_pop,
    input wire [3:0] tx_opcode,
    input wire [7:0] tx_argument,
    output wire [39:0] tx_quad,
    input wire [39:0] rx_quad,
    output wire [39:0] rx_data,
    output wire rx_valid,
    output reg locked, fault,
    output wire frame_valid, corrected,
    output reg [3:0] rx_opcode,
    output reg [7:0] rx_argument,
    output reg [6:0] rx_gap
);
    wire pop_wired, pop_iq;
    // The H2D header permits threshold commands only under wired ownership.
    wire threshold = tx_opcode == 5 || tx_opcode == 6;
    wire suppress = payload_iq && threshold;
    pt_quad_link_tx tx(.clk(clk), .rst_n(tx_rst_n), .payload_iq(payload_iq),
        .wire_data(tx_data), .iq_data(tx_data), .wire_quads(tx_quads), .iq_quads(tx_quads),
        .wire_pop(pop_wired), .iq_pop(pop_iq), .out_quad(tx_quad),
        .opcode(suppress ? 4'd0 : tx_opcode), .argument(suppress ? 8'd0 : tx_argument),
        .gain_commit(1'b0), .gain_arg(7'd0), .mk_seen(1'b0), .pre_quads(6'd0),
        .gap(7'd0), .gain_echo());
    assign tx_pop = pop_wired | pop_iq;

    localparam [39:0] T0 = {10'h12c,10'h2d3,10'h05a,10'h3a5};
    localparam [39:0] T1 = {10'h1e1,10'h21e,10'h096,10'h369};
    reg [39:0] previous;
    wire [69:0] window = {rx_quad[29:0],previous};
    wire [39:0] candidate [0:3];
    wire [3:0] found;
    reg [3:0] first_seen;
    reg [1:0] rotation;
    reg [7:0] waited;
    genvar r;
    for (r=0; r<4; r=r+1) begin : align
        assign candidate[r] = window[r*10 +: 40];
        assign found[r] = first_seen[r] && candidate[r] == T1;
        always @(posedge clk or negedge rx_rst_n)
            if (!rx_rst_n) first_seen[r] <= 0;
            else first_seen[r] <= candidate[r] == T0;
    end
    reg [39:0] aligned;
    reg active;
    always @(posedge clk) begin
        previous <= rx_quad;
        aligned <= candidate[rotation];
    end

    wire [29:0] fields;
    wire decodable, changed;
    fpga_header_decode decoder(aligned, fields, decodable, changed);
    wire [5:0] wc = fields[5:0], qc = fields[11:6];
    wire [5:0] count = payload_iq ? qc : wc;
    wire [3:0] op = fields[21:18];
    wire [7:0] arg = fields[29:22];
    wire gain_status = payload_iq && op == 4;
    // pt_core emits a NOP or an RF gain-status echo on D2H. The
    // inactive wired count in an echo carries gap[5:0].
    wire status_ok = (op == 0 && arg == 0) || (gain_status && arg[4:0] <= 16);
    wire owner_ok = payload_iq ? (wc == 0 || gain_status) : qc == 0;
    reg [5:0] expected_seq, left;
    reg [3:0] beat;
    reg header_ok, fixed_header;
    wire guard = beat == 1;
    assign frame_valid = active && !fault && guard && header_ok && aligned[9:0] == 10'h2d3;
    assign corrected = frame_valid && fixed_header;
    wire release_words = active && !fault && (frame_valid || beat >= 2);
    wire [2:0] slots = guard ? 3'd3 : 3'd4;
    wire [2:0] take = !release_words ? 3'd0 : left >= {3'd0,slots} ? slots : left[2:0];
    wire [39:0] words = guard ? {10'd0,aligned[39:10]} : aligned;
    pt_quad_collect collect(clk, rx_rst_n, words, take, rx_data, rx_valid);

    always @(posedge clk or negedge rx_rst_n) begin
        if (!rx_rst_n) begin
            locked <= 0; active <= 0; fault <= 0; waited <= 0; rotation <= 0;
            beat <= 0; expected_seq <= 0; left <= 0; header_ok <= 0; fixed_header <= 0;
            rx_opcode <= 0; rx_argument <= 0; rx_gap <= 0;
        end else begin
            active <= locked; // aligned registers the first header one clock after T1
            if (!locked && !fault) begin
                if (|found) begin
                    rotation <= found[0] ? 0 : found[1] ? 1 : found[2] ? 2 : 3;
                    locked <= 1;
                end else if (&waited) fault <= 1;
                else waited <= waited + 1'b1;
            end
            if (active && !fault) begin
                beat <= beat + 1'b1;
                if (beat == 0) begin
                    left <= count;
                    header_ok <= decodable && fields[17:12] == expected_seq &&
                                 count <= 59 && owner_ok && status_ok;
                    fixed_header <= changed;
                    rx_opcode <= op; rx_argument <= arg;
                    rx_gap <= gain_status ? {arg[7],wc} : 7'd0;
                end else begin
                    left <= left - {3'd0,take};
                    if (guard && !frame_valid) fault <= 1;
                end
                if (beat == 15) expected_seq <= expected_seq + 1'b1;
            end
        end
    end
endmodule

module fpga_header_decode (
    input wire [39:0] header,
    output wire [29:0] fields,
    output wire valid, changed
);
    wire [5:0] syndrome;
    genvar k, pos;
    for (k=0; k<6; k=k+1) begin : parity_row
        wire [35:0] row;
        for (pos=1; pos<=36; pos=pos+1) begin : column
            assign row[pos-1] = pos[k] ? header[pos-1] : 1'b0;
        end
        assign syndrome[k] = ^row;
    end
    wire odd = ^header[36:0];
    wire [2:0] tag_error = header[39:37] ^ 3'b101;
    wire clean_code = !odd && syndrome == 0;
    wire one_tag = tag_error == 1 || tag_error == 2 || tag_error == 4;
    // Syndrome zero with odd parity means the overall parity bit changed.
    // The three known tag bits are outside the shortened Hamming code.
    assign valid = (tag_error == 0 && (clean_code || (odd && syndrome <= 36))) ||
                   (one_tag && clean_code);
    assign changed = valid && (odd || one_tag);
    integer p, d;
    reg [29:0] data;
    always @* begin
        d=0; data=0;
        for (p=1; p<=36; p=p+1) begin
            if ((p & (p-1)) != 0) begin
                data[d] = header[p-1] ^ (odd && syndrome == p[5:0]);
                d=d+1;
            end
        end
    end
    assign fields = data;
endmodule
`default_nettype wire
