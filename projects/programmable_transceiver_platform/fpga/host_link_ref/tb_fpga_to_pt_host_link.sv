// Bit-exact echo through both physical banks. Only the test FIFO and error
// injector are between the unmodified chip's H2D consumer and D2H producer.
`timescale 1ns/1ps
`default_nettype none
module tb_fpga_to_pt_host_link;
    reg ref_clk = 0;
    always #3.2 ref_clk = !ref_clk;
    reg rst_n = 1, clocks_on = 0, phy_rst_n = 1, forward_en = 0;
    reg host_run = 1, chip_run = 1;
    reg [1:0] rate = 0, mode = 0;
    reg payload_iq = 0;
    integer damage = 0;
    localparam TOTAL = 1027; // spans sequence wrap and a short final frame

    wire link_clk, word_clk, hold_n, core_clk, core_rst_n;
    wire [9:0] d2h, h2d;
    wire d2h_clk, h2d_clk, quad_clk;
    wire [39:0] from_host, from_chip, rx_pins_quad, tx_pins_quad;
    wire overflow, underflow;
    pt_host_rate_clock rates(.clk(ref_clk), .rst_n(rst_n), .rate(rate),
        .out_clk(link_clk), .word_clk(word_clk), .hold_n(hold_n));

    // Word counter follows the registered training output on the chip side.
    localparam [39:0] T1 = {10'h1e1,10'h21e,10'h096,10'h369};
    integer frame = -1;
    reg [3:0] beat = 0;
    always @(posedge core_clk)
        if (!chip_run) begin frame <= -1; beat <= 0; end
        else if (frame < 0) begin
            if (from_chip == T1) frame <= 0;
        end else begin
            beat <= beat + 1'b1;
            if (beat == 15) frame <= frame + 1;
        end
    wire inject = frame == 8 && beat == 0;
    wire [39:0] mask = damage == 1 ? 40'h4 : damage == 2 ? 40'h14 : 40'd0;
    pt_host_link chip_phy(.rst_n(rst_n && hold_n), .mode(mode),
        .d2h_enable(clocks_on), .h2d_clk(h2d_clk), .h2d_pin(h2d),
        .link_clk(link_clk), .word_clk(word_clk), .core_clk(core_clk),
        .core_rst_n(core_rst_n), .core_rel_n(), .h2d_quad(from_host),
        .d2h_quad(from_chip ^ (inject ? mask : 40'd0)), .d2h_pin(d2h),
        .d2h_clk_pin(d2h_clk), .d2h_stagger(1'b0), .d2h_oe(),
        .h2d_overflow(overflow), .h2d_underflow(underflow));

    // Model the two MMCM outputs at the selected forwarded pin period.
    realtime quarter;
    reg capture_clk = 0, forward_clk = 0;
    always @(d2h_clk) begin
        capture_clk <= #(quarter) d2h_clk;
        forward_clk <= #((mode == 0 ? 2 : 3)*quarter) d2h_clk;
    end
    fpga_host_phy phy(.rst_n(phy_rst_n), .mode(mode), .capture_clk(capture_clk),
        .forward_clk(forward_clk), .forward_en(forward_en), .d2h(d2h),
        .h2d(h2d), .h2d_clk(h2d_clk), .quad_clk(quad_clk),
        .rx_quad(rx_pins_quad), .tx_quad(tx_pins_quad));

    // Chronological test vectors include signed I/Q extrema and arbitrary
    // 10-bit wired groups. RF uses the native two 12-bit slots per pair.
    function automatic [9:0] value10(input integer n);
        case (n % 11)
            0: value10 = 10'h200;
            1: value10 = 10'h1ff;
            default: value10 = 10'((n*73) ^ (n>>2) ^ (n*19>>3));
        endcase
    endfunction
    function automatic [39:0] stimulus(input integer n);
        integer k, b;
        reg [9:0] sample_value;
        begin
            for (k=0; k<40; k=k+1) begin
                b = 40*n+k;
                sample_value = value10(payload_iq ? b/12 : b/10);
                if (payload_iq)
                    stimulus[k] = (b%12 < 2) ? 1'b0 : sample_value[(b%12)-2];
                else begin
                    // Both K28.5 disparities followed by raw wired words.
                    if (n < 4)
                        sample_value = ((b/10)%2 == 0) ? 10'b0101111100 : 10'b1010000011;
                    stimulus[k] = sample_value[b%10];
                end
            end
        end
    endfunction

    integer sent = 0, put = 0, get = 0, echoed = 0;
    wire [5:0] tx_count = TOTAL-sent > 32 ? 6'd32 : 6'(TOTAL-sent);
    wire [39:0] source = stimulus(sent);
    wire [3:0] threshold = payload_iq ? 4'd0 : sent < 250 ? 4'd5 : 4'd6;
    wire [7:0] argument = payload_iq ? 8'd0 : threshold == 5 ? 8'h80 : 8'hff;
    wire pop, rx_valid, locked, corrected, rejected, frame_valid;
    wire [39:0] received;
    fpga_quad_framer partner(.clk(quad_clk), .tx_rst_n(host_run), .rx_rst_n(host_run),
        .payload_iq(payload_iq), .tx_data(source), .tx_quads(tx_count),
        .tx_pop(pop), .tx_opcode(threshold), .tx_argument(argument),
        .tx_quad(tx_pins_quad), .rx_quad(rx_pins_quad),
        .rx_data(received), .rx_valid(rx_valid), .locked(locked),
        .frame_valid(frame_valid), .corrected(corrected), .fault(rejected),
        .rx_opcode(), .rx_argument(), .rx_gap());
    wire [39:0] words, assembled;
    wire [2:0] wc, qc;
    wire cv, chip_fault, chip_locked, push, wp, qp;
    wire [3:0] op;
    wire [7:0] arg;
    pt_quad_link_rx chip_rx(.clk(core_clk), .rst_n(chip_run), .payload_iq(payload_iq),
        .in_quad(from_host), .wire_ready(1'b1), .iq_ready(1'b1), .data(words),
        .wire_count(wc), .iq_count(qc), .command_valid(cv), .fault(chip_fault),
        .locked(chip_locked), .opcode(op), .argument(arg));
    pt_quad_collect collect(core_clk, chip_run, words, wc | qc, assembled, push);

    reg [39:0] fifo [0:63];
    wire [5:0] available = 6'(put-get);
    pt_quad_link_tx chip_tx(.clk(core_clk), .rst_n(chip_run), .payload_iq(payload_iq),
        .wire_data(fifo[get%64]), .iq_data(fifo[get%64]),
        .wire_quads(available), .iq_quads(available), .opcode(4'd0),
        .argument(8'd0), .wire_pop(wp), .iq_pop(qp), .out_quad(from_chip),
        .gain_commit(1'b0), .gain_arg(7'd0), .mk_seen(1'b0),
        .pre_quads(6'd0), .gap(7'd0), .gain_echo());

    reg saw_a = 0, saw_b = 0;
    always @(posedge core_clk) if (chip_run) begin
        if (chip_fault !== 0 || overflow !== 0 || underflow !== 0)
            $fatal(1,"chip fault=%b locked=%b H2D overflow=%b underflow=%b quad=%h",chip_fault,chip_locked,overflow,underflow,from_host);
        if ((payload_iq ? wc : qc) !== 0 || (payload_iq ? wp : qp) !== 0)
            $fatal(1,"inactive owner used");
        if (cv) case ({op,arg})
            12'h000: ;
            12'h580: if (!payload_iq) saw_a <= 1; else $fatal;
            12'h6ff: if (!payload_iq) saw_b <= 1; else $fatal;
            default: $fatal(1,"unexpected H2D command %h %h",op,arg);
        endcase
        if (push) begin
            if (assembled !== stimulus(put) || put >= TOTAL || available >= 63)
                $fatal(1,"H2D quad %0d mismatch or overflow",put);
            fifo[put%64] <= assembled;
            put <= put+1;
        end
        if (wp || qp) begin
            if (available == 0) $fatal(1,"chip TX popped empty FIFO");
            get <= get+1;
        end
    end

    integer fixes = 0, frames = 0;
    always @(posedge quad_clk) if (host_run) begin
        if (pop) begin
            if (sent >= TOTAL) $fatal(1,"host TX popped empty FIFO");
            sent <= sent+1;
        end
        if (frame_valid) frames <= frames+1;
        if (corrected) fixes <= fixes+1;
        if (rx_valid) begin
            if (received !== stimulus(echoed) || echoed >= TOTAL)
                $fatal(1,"D2H quad %0d got %h expected %h",echoed,received,stimulus(echoed));
            echoed <= echoed+1;
        end
        if (damage != 2 && rejected !== 0) $fatal(1,"host rejected frame %0d",frames);
    end

    realtime last_edge = -1.0;
    always @(h2d_clk) if (phy_rst_n && $realtime > 1 && !$isunknown(h2d_clk)) begin
        if (last_edge > 0 && $realtime-last_edge < 2*quarter-0.002)
            $fatal(1,"short H2D clock pulse");
        last_edge = $realtime;
    end

    // Count the good advertised words on the chip side. A damaged frame
    // must not release even its guard-beat payload into the FPGA collector.
    wire [29:0] published;
    fpga_header_decode published_header(from_chip, published, , );
    integer published_words = 0;
    always @(posedge core_clk) if (frame >= 0 && frame < 8 && beat == 0)
        published_words <= published_words + (payload_iq ? published[11:6] : published[5:0]);

    task check_reclock;
        realtime t;
        begin
            // Follow the stopped-only protocol with clocks at their old
            // frequency until the FPGA has finished forwarding its last pulse.
            @(negedge core_clk); chip_run=0; host_run=0; phy_rst_n=0; clocks_on=0;
            repeat (32) @(negedge ref_clk);
            if (h2d_clk !== 0 || d2h_clk !== 0) $fatal(1,"clock remained active at stop");
            if (mode == 0) begin mode=2; rate=2; end
            else begin mode=0; rate=0; end
            quarter = 1.6*(1<<rate)/(mode == 0 ? 1 : 2);
            repeat (48) @(negedge ref_clk);
            clocks_on=1;
            repeat (8) @(negedge forward_clk);
            if (h2d_clk !== 0) $fatal(1,"clock forwarded while parked");
            phy_rst_n=1;
            #0.3; forward_en=1;
            @(posedge h2d_clk);
            repeat (8) begin
                t=$realtime;
                @(negedge h2d_clk);
                if ($realtime-t < 2*quarter-0.002 || $realtime-t > 2*quarter+0.002) $fatal(1,"high pulse after restart");
                t=$realtime;
                @(posedge h2d_clk);
                if ($realtime-t < 2*quarter-0.002 || $realtime-t > 2*quarter+0.002) $fatal(1,"low pulse after restart");
            end
        end
    endtask
    integer before_fault;
    initial begin
        if (!$value$plusargs("RATE=%d",rate)) rate=0;
        if (!$value$plusargs("MODE=%d",mode)) mode=0;
        if (!$value$plusargs("IQ=%d",payload_iq)) payload_iq=0;
        if (!$value$plusargs("DAMAGE=%d",damage)) damage=0;
        quarter = 1.6*(1<<rate)/(mode == 0 ? 1 : 2);
        #0.1; rst_n=0; phy_rst_n=0; host_run=0; chip_run=0;
        repeat (4) @(negedge ref_clk);
        rst_n=1;
        repeat (48) @(negedge ref_clk);
        if (!hold_n) $fatal(1,"rate switch did not settle");
        clocks_on=1;
        repeat (6) @(negedge capture_clk);
        phy_rst_n=1; forward_en=1;
        repeat (24) @(negedge core_clk);
        // Both receivers armed before either training prefix arrives at its pins.
        chip_run=1;
        @(negedge quad_clk); host_run=1;
        if (damage == 2) begin
            wait (rejected);
            if (frames != 8 || fixes != 0 || echoed == 0) $fatal(1,"wrong frame rejected");
            repeat (4) @(negedge quad_clk); // drain collector pipeline
            before_fault=echoed;
            if (echoed != published_words/4) $fatal(1,"payload escaped rejected frame");
            repeat (32) @(negedge quad_clk);
            if (!rejected || frames != 8 || before_fault != echoed) $fatal(1,"bad frame released");
        end else begin
            wait (echoed == TOTAL);
            repeat (32) @(negedge quad_clk);
            if (sent != TOTAL || put != TOTAL || get != TOTAL || fixes != damage ||
                frames < 65 || !locked || !chip_locked || (!payload_iq && !(saw_a && saw_b)))
                $fatal(1,"incomplete transfer or correction");
        end
        @(posedge h2d_clk); #0.2; forward_en=0;
        repeat (5) @(posedge forward_clk);
        if (h2d_clk !== 0) $fatal(1,"H2D clock did not park low");
        $display("PASS mode=%0d div=%0d iq=%0d damage=%0d echoed=%0d frames=%0d corrected=%0d rejected=%b",
                 mode,1<<rate,payload_iq,damage,echoed,frames,fixes,rejected);
        check_reclock();
        $display("PASS stopped rate/mode change to mode=%0d div=%0d",mode,1<<rate);
        $finish;
    end
    initial begin #150000; $fatal(1,"timeout sent=%0d put=%0d get=%0d echoed=%0d",sent,put,get,echoed); end
endmodule
`default_nettype wire
