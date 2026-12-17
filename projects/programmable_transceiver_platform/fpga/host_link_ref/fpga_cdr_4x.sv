// NRZ recovery from the die's chronological raw slicer samples. Keep the
// most recent transition phase mod 4, and strobe two samples later. The
// per-sample mask represents insertions/deletions at phase slips and avoids
// a fixed ten-bits-per-quad assumption.
`default_nettype none
module fpga_cdr_4x (
    input wire clk, rst_n,
    input wire [39:0] samples,
    input wire valid,
    output reg [39:0] bits, bit_valid
);
    reg last_sample, have_previous, tracking;
    reg [1:0] edge_phase;
    wire [39:0] changes = (samples ^ {samples[38:0],last_sample}) &
                          {{39{1'b1}},have_previous};
    integer i;
    reg [1:0] phase;
    reg acquired;
    reg [39:0] strobes;
    always @* begin
        phase = edge_phase;
        acquired = tracking;
        for (i=0; i<40; i=i+1) begin
            if (changes[i]) begin
                phase = i[1:0];
                acquired = 1;
            end
            // Flipping the high phase bit adds half of a four-sample UI.
            strobes[i] = acquired && (i[1:0] == (phase ^ 2'd2));
        end
    end
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            last_sample <= 0; have_previous <= 0; tracking <= 0; edge_phase <= 0;
            bits <= 0; bit_valid <= 0;
        end else begin
            bit_valid <= valid ? strobes : 40'd0;
            if (valid) begin
                last_sample <= samples[39]; have_previous <= 1;
                tracking <= acquired; edge_phase <= phase;
                bits <= samples;
            end
        end
    end
endmodule
`default_nettype wire
