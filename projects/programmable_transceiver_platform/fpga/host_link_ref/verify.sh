#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
rtl=../../rtl
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

sim() {
    iverilog -V 2>&1 | sed -n '1p'
    iverilog -g2012 -s tb_fpga_to_pt_host_link -o "$tmp/link" \
        tb_fpga_to_pt_host_link.sv fpga_host_phy.sv fpga_quad_framer.sv \
        "$rtl"/pt_{host_link,quad_link,dense_header,cells,fifo,pattern}.sv
    local mode rate owner damage
    while read -r mode rate owner damage; do
        vvp "$tmp/link" "+MODE=$mode" "+RATE=$rate" "+IQ=$owner" "+DAMAGE=$damage"
    done <<'CASES'
0 0 0 0
0 0 1 1
0 1 0 1
0 2 1 0
1 1 0 0
2 2 1 1
2 2 0 2
CASES
    iverilog -g2012 -s tb_fpga_payload -o "$tmp/payload" tb_fpga_payload.sv \
        fpga_quad_framer.sv fpga_iq10.sv fpga_cdr_4x.sv \
        "$rtl"/pt_{quad_link,dense_header,quad_gearbox}.sv
    vvp "$tmp/payload"
}

# Record the check and latch selection directly from the synthesis log.
smoke() {
    local top=$1 script=$2
    # shellcheck disable=SC2016 # Yosys internal cell types have literal dollar signs.
    local latches='t:$dlatch t:$adlatch t:$dlatchsr t:$_DLATCH* t:LDCE t:LDPE t:LDCPE'
    yosys -Q -T -q -l "$tmp/synth.log" -p \
        "$script; check -assert; select -assert-none $latches; select -count $latches"
    printf '%s\n' "$top"
    tail -n 2 "$tmp/synth.log"
}

synth() {
    yosys -V
    local top
    local sources=(fpga_host_phy.sv fpga_quad_framer.sv fpga_iq10.sv fpga_cdr_4x.sv
                   "$rtl"/pt_{quad_link,dense_header,quad_gearbox}.sv)
    local input="read_verilog -sv ${sources[*]}"
    for top in fpga_host_phy fpga_quad_framer fpga_cdr_4x fpga_iq10_pack fpga_iq10_unpack; do
        smoke "$top (generic)" "$input; hierarchy -check -top $top; proc; select -assert-none t:\$dlatch t:\$adlatch t:\$dlatchsr; synth -top $top"
    done
    smoke "fpga_host_phy (xc7, 10 IDDR, 11 ODDR)" \
        'read_verilog -sv -D FPGA_XILINX7 fpga_host_phy.sv; synth_xilinx -family xc7 -top fpga_host_phy; select -assert-count 10 t:IDDR; select -assert-count 11 t:ODDR'
    smoke "mmcm_idelay_wrapper_template (xc7, MMCM, IDELAYCTRL, 10 IDELAYE2)" \
        'read_verilog -sv mmcm_idelay_wrapper_template.sv; synth_xilinx -family xc7 -top mmcm_idelay_wrapper_template; select -assert-count 1 t:MMCME2_ADV; select -assert-count 1 t:IDELAYCTRL; select -assert-count 10 t:IDELAYE2'
}

case "${1:-all}" in
    sim) sim ;;
    synth) synth ;;
    all) sim; synth ;;
    *) echo "usage: $0 [sim|synth|all]" >&2; exit 2 ;;
esac
