// FPGA signed samples use the high ten bits of each native pt_rf 12-bit
// slot (MODE8=0). Reuse the chip's nibble reservoirs so a pair may cross
// a quad or frame boundary. Connect these endpoints via application FIFOs.
`default_nettype none
module fpga_iq10_pack (
    input wire clk, rst_n, valid,
    input wire signed [9:0] i_sample, q_sample,
    output wire [39:0] quad,
    output wire push
);
    pt_sample_pack packer(.clk(clk), .rst_n(rst_n), .mode8(1'b0),
        .sample({q_sample,2'b00,i_sample,2'b00}), .valid(valid),
        .quad(quad), .push(push), .flush(1'b0), .base());
endmodule

module fpga_iq10_unpack (
    input wire clk, rst_n, quad_valid, sample_ready,
    input wire [39:0] quad,
    output wire quad_ready, sample_valid,
    output wire signed [9:0] i_sample, q_sample
);
    wire [23:0] pair;
    pt_sample_unpack unpacker(.clk(clk), .rst_n(rst_n), .mode8(1'b0),
        .quad(quad), .in_valid(quad_valid), .in_ready(quad_ready),
        .sample(pair), .out_valid(sample_valid), .out_ready(sample_ready));
    assign i_sample = pair[11:2];
    assign q_sample = pair[23:14];
endmodule
`default_nettype wire
