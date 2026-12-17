// Focused checks for the header code and the two application-side adapters.
`timescale 1ns/1ps
`default_nettype none
module tb_fpga_payload;
    reg clk = 0;
    always #5 clk = !clk;

    reg [29:0] fields = 0;
    reg [39:0] flip = 0;
    wire [39:0] encoded;
    wire [29:0] decoded;
    wire decodable, changed;
    pt_dense_header #(.ALIGN(0),.STAGES(0)) encoder(clk,fields,encoded);
    fpga_header_decode decoder(encoded ^ flip,decoded,decodable,changed);
    task test_header;
        integer a,b;
        begin
            fields = 30'h36b59c37; #1;
            if ({decodable,changed,decoded} !== {2'b10,fields}) $fatal(1,"clean header");
            for (a=0; a<40; a=a+1) begin
                flip=40'd1<<a; #1;
                if ({decodable,changed,decoded} !== {2'b11,fields}) $fatal(1,"single bit %0d",a);
                for (b=a+1; b<40; b=b+1) begin
                    flip=(40'd1<<a) | (40'd1<<b); #1;
                    if (decodable !== 1'b0) $fatal(1,"double bits %0d %0d",a,b);
                end
            end
            $display("PASS SECDED 40 single-bit corrections and 780 double-bit rejections");
        end
    endtask

    reg iq_rst_n = 0, iq_valid = 0, sample_ready = 0;
    reg signed [9:0] tx_i, tx_q;
    wire signed [9:0] rx_i, rx_q;
    wire [39:0] packed_quad;
    wire push, quad_ready, sample_valid;
    reg [39:0] fifo [0:11];
    integer wr=0, rd=0, pairs=0, tick=0;
    fpga_iq10_pack packer(clk,iq_rst_n,iq_valid,tx_i,tx_q,packed_quad,push);
    fpga_iq10_unpack unpacker(clk,iq_rst_n,rd<wr,sample_ready,fifo[rd%12],
                              quad_ready,sample_valid,rx_i,rx_q);
    function automatic signed [9:0] i_code(input integer n);
        i_code = n == 0 ? -10'sd512 : 10'(n*67+319);
    endfunction
    function automatic signed [9:0] q_code(input integer n);
        q_code = n == 0 ? 10'sd511 : 10'(n*37-167);
    endfunction
    always @(posedge clk) if (iq_rst_n) begin
        if (push) begin
            if (wr>=12) $fatal(1,"too many RF quads");
            if (wr==0 && packed_quad[23:0] !== {10'h1ff,2'b00,10'h200,2'b00})
                $fatal(1,"native Q/I ordering or scaling");
            fifo[wr] <= packed_quad; wr <= wr+1;
        end
        if (quad_ready && rd<wr) rd <= rd+1;
        if (sample_valid && sample_ready) begin
            if ({rx_i,rx_q} !== {i_code(pairs),q_code(pairs)}) $fatal(1,"I/Q pair %0d",pairs);
            pairs <= pairs+1;
        end
    end
    task test_iq;
        integer sent;
        begin
            @(negedge clk); iq_rst_n=1; sent=0;
            for (tick=0; tick<90; tick=tick+1) begin
                iq_valid=sent<20 && tick%3!=2;
                sample_ready=tick%5<3;
                tx_i=i_code(sent); tx_q=q_code(sent);
                if (iq_valid) sent=sent+1;
                @(negedge clk);
            end
            if (wr!=12 || rd!=12 || pairs!=20) $fatal(1,"incomplete RF reservoir check");
            $display("PASS signed IQ10 20 pairs across 12 native quads with stalls");
        end
    endtask

    reg cdr_rst_n = 0, cdr_valid = 0;
    reg [39:0] samples = 0;
    wire [39:0] bits, strobes;
    fpga_cdr_4x cdr(clk,cdr_rst_n,samples,cdr_valid,bits,strobes);

    // The first transition starts bit zero. A 3- or 5-tick bit every
    // 17 bits moves edges through all four local sample phases. Include
    // long runs with no transitions, valid gaps, and quad boundaries.
    function automatic nrz(input integer n);
        nrz = ((n%7)<4) ^ ((n%37)<14);
        if (n<11) nrz=1;
    endfunction
    task test_cdr(input integer drift, offset);
        integer i,j,k,used,received,nsamples;
        reg stream [0:1279];
        begin
            @(negedge clk); cdr_rst_n=0; cdr_valid=0;
            @(negedge clk); cdr_rst_n=1; used=0; received=0;
            for (i=0; i<4+offset; i=i+1) begin stream[used]=0; used=used+1; end
            for (i=0; i<270; i=i+1) begin
                nsamples=4 + (i%17==5 ? drift : 0);
                for (j=0; j<nsamples; j=j+1) begin stream[used]=nrz(i); used=used+1; end
            end
            // Score complete quads. Tail padding extends the last bit, so
            // the count before padding is checked independently as well.
            for (i=0; i<used; i=i+40) begin
                cdr_valid=0; @(negedge clk);
                if (strobes !== 0) $fatal(1,"CDR output during valid gap");
                for (j=0; j<40; j=j+1)
                    samples[j]=i+j<used ? stream[i+j] : stream[used-1];
                cdr_valid=1; @(negedge clk);
                for (k=0; k<40 && i+k<used; k=k+1) if (strobes[k]) begin
                    if (bits[k] !== nrz(received)) $fatal(1,"CDR bit %0d drift=%0d",received,drift);
                    received=received+1;
                end
            end
            if (received != 270) $fatal(1,"CDR recovered %0d of 270",received);
            $display("PASS 4x CDR offset=%0d slip=%0d recovered=%0d",offset,drift,received);
        end
    endtask

    reg frame_rst_n=0;
    reg [39:0] rx_quad=0;
    wire frame_valid, rx_valid, fault, locked;
    wire [39:0] rx_data;
    wire [3:0] opcode;
    wire [7:0] argument;
    wire [6:0] gap;
    fpga_quad_framer rx(.clk(clk), .tx_rst_n(1'b0), .rx_rst_n(frame_rst_n),
        .payload_iq(1'b1), .tx_data(40'd0), .tx_quads(6'd0), .tx_pop(),
        .tx_opcode(4'd0), .tx_argument(8'd0), .tx_quad(), .rx_quad(rx_quad),
        .rx_data(rx_data), .rx_valid(rx_valid), .locked(locked), .fault(fault),
        .frame_valid(frame_valid), .corrected(), .rx_opcode(opcode),
        .rx_argument(argument), .rx_gap(gap));
    integer accepted, quads;
    always @(posedge clk) begin
        if (!frame_rst_n) begin accepted<=0; quads<=0; end
        else begin
            if (frame_valid) begin
                if ({opcode,argument,gap} !== {4'd4,8'h90,7'd69})
                    $fatal(1,"RF gain status");
                accepted<=accepted+1;
            end
            if (rx_valid) begin
                if (rx_data !== 40'h3ff00807e1) $fatal(1,"RF gain frame data");
                quads<=quads+1;
            end
        end
    end
    task test_alignment(input integer rotation);
        reg [9:0] stream [0:151];
        integer i,h;
        begin
            @(negedge clk); frame_rst_n=0;
            for (i=0; i<152; i=i+1) stream[i]=0;
            {stream[rotation+3],stream[rotation+2],stream[rotation+1],stream[rotation]} =
                {10'h12c,10'h2d3,10'h05a,10'h3a5};
            h=rotation+4;
            {stream[h+3],stream[h+2],stream[h+1],stream[h]} =
                {10'h1e1,10'h21e,10'h096,10'h369};
            h=h+4;
            fields={8'h90,4'd4,6'd0,6'd4,6'd5}; #1;
            for (i=0; i<4; i=i+1) stream[h+i]=encoded[10*i+:10];
            stream[h+4]=10'h2d3;
            {stream[h+8],stream[h+7],stream[h+6],stream[h+5]}=40'h3ff00807e1;
            h=h+64;
            case (rotation)
                0: fields={8'd0,4'd0,6'd1,6'd4,6'd0}; // wrong guard below
                1: fields={8'd0,4'd0,6'd0,6'd4,6'd0}; // repeated sequence
                2: fields={8'd0,4'd0,6'd1,6'd60,6'd0}; // excess count
                3: fields={8'd0,4'd0,6'd1,6'd4,6'd1}; // inactive owner
            endcase
            #1;
            for (i=0; i<4; i=i+1) stream[h+i]=encoded[10*i+:10];
            stream[h+4]=rotation==0 ? 10'h2d2 : 10'h2d3;
            @(negedge clk); frame_rst_n=1;
            for (i=0; i<152; i=i+4) begin
                rx_quad={stream[i+3],stream[i+2],stream[i+1],stream[i]};
                @(negedge clk);
            end
            if ({locked,fault} !== 2'b11 || accepted != 1 || quads != 1)
                $fatal(1,"training rotation %0d or bad frame released",rotation);
            $display("PASS rotation=%0d RF gain status and malformed frame rejection",rotation);
        end
    endtask

    integer offset;
    initial begin
        test_header();
        test_iq();
        for (offset=0; offset<4; offset=offset+1) begin
            test_alignment(offset);
            test_cdr(-1,offset);
            test_cdr(1,offset);
        end
        $finish;
    end
endmodule
`default_nettype wire
