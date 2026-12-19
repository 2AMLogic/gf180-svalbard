#!/usr/bin/env bash
# End-to-end regeneration of pt_rf-v12 and pt_wired-v13 from published v11 releases + git tags.
#
# Environment used for the manufactured Shuttle G803 runs:
#   - wafer-space/gf180mcu-precheck 1.8.3 Nix devshell (KLayout 0.30.14, Magic 8.3.706, OpenROAD lln-26.4.post5)
#   - Shuttle PDK: open_pdks 18519922fbe66f4bb44388c662ab9bb1daa19f53 (fill scripts identical to 792ef67037d74c8c51811eab3ce23cf793491296)
#
# Note on byte-hashes vs 0-DBU layout equivalence:
#   1. Step 1 (rebuild_unfilled_from_v11.py) is single-threaded with gds2_write_timestamps=False and reproduces
#      the EXACT unfilled GDS SHA-256 hashes:
#        - pt_rf-v12    unfilled: 841d0635dd8799a1898252620b9751a77b76e8351de4723143d44a43d9f2bab8
#        - pt_wired-v13 unfilled: 91ce0954b0f760fbbddbb9c80f6721cf4102296082023ff70a0c2e6b05b9e331
#   2. Step 2 (run_fill.sh analog 4) invokes the PDK's KLayout RBA::TilingProcessor with 4 worker threads (thr=4).
#      Every polygon and cell placement is 100% 0-DBU deterministic (pya.LayoutDiff().compare(a, b, 0, 0) == True,
#      0 XOR polygons on all layers), while raw GDSII AREF/SREF record ordering inside *_FILL container cells
#      depends on 4-thread tile completion order (and strip_fill.py writes BGNLIB timestamps before Step 3 strips them).
#   3. Step 3 (ip/stage_v13_corner_art.py) is single-threaded and writes with gds2_write_timestamps=False
#      (producing ba307cff... for pt_rf-v12 from pre-art 5c691325..., and 083f6b1d... for pt_wired-v13 from pre-art 3ec7b04b...).
#
# Usage:
#   ./regenerate_filled_gds.sh <rf|wired> <REPO_AT_TAG> <V11_FILLED_GDS> <MANIFEST_JSON> <PDK_GF180MCUD_DIR> <RUN_DIR>

set -euo pipefail

CHIP="${1:?Usage: $0 <rf|wired> <repo_dir> <v11_filled_gds> <manifest_json> <pdk_gf180mcuD_dir> <run_dir>}"
REPO="$(cd "$2" && pwd)"
V11_GDS="$3"
MANIFEST_JSON="$4"
PDK_GF180MCUD="$(cd "$5" && pwd)"
RUN="$(mkdir -p "$6" && cd "$6" && pwd)"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

SO="$REPO/projects/programmable_transceiver_platform/integration/signoff"

mkdir -p "$RUN/chip" "$RUN/fill"
cp "$MANIFEST_JSON" "$RUN/chip/manifest.json"

# 1. Rebuild exact unfilled pt_chip_top.gds from v11 + tagged macro GDS(es)
python3 "$SCRIPT_DIR/rebuild_unfilled_from_v11.py" \
  --chip "$CHIP" \
  --v11-gds "$V11_GDS" \
  --repo "$REPO" \
  --out-gds "$RUN/chip/pt_chip_top.gds"

# 2. Run official Svalbard full-die analog dummy fill + strip_fill + keepouts_check --fill-assert
#    (uses run_fill.sh analog 4, or direct KLayout invocation if running natively inside precheck 1.8.3 devshell)
export SIGNOFF_CHIP="$CHIP"
export SIGNOFF_RUN="$RUN"
export PDK_LIVE="$PDK_GF180MCUD/libs.tech/klayout/tech"

if command -v docker >/dev/null 2>&1; then
  "$SO/fill/run_fill.sh" analog 4 chip/pt_chip_top.gds
else
  # Native KLayout equivalent of run_fill.sh analog 4 (when already inside precheck-1.8.3 Nix devshell)
  python3 "$SO/fill/keepouts_check.py" --run "$RUN"
  klayout -b -zz -r "$SO/fill/keepout.py" \
    -rd inp=chip/pt_chip_top.gds -rd out=fill/analog_ko.gds -rd kset=analog
  IA=""; MG=""
  if [ "$CHIP" = "rf" ]; then IA="1,2"; MG="1,2"; fi
  OMP_NUM_THREADS=1 klayout -b -zz -r "$SO/fill/fill_wrap.rb" \
    -rd "input=$RUN/fill/analog_ko.gds" \
    -rd "output=$RUN/fill/analog_filled.gds" \
    -rd thr=4 \
    -rd "ignore_active=$IA" \
    -rd "metal_dense=$MG" \
    -rd "pdkscripts=$PDK_LIVE/scripts" \
    > "$RUN/fill/analog_fill.log" 2>&1
  rm -f "$RUN/fill/analog_ko.gds"
  klayout -b -zz -r "$SO/fill/strip_fill.py" \
    -rd inp=fill/analog_filled.gds -rd boxes=fill/analog_ko.json -rd out=fill/analog_stripped.gds
  python3 "$SO/fill/keepouts_check.py" --fill-assert "$RUN/fill/analog_stripped.assert.json"
  mv "$RUN/fill/analog_stripped.gds" "$RUN/fill/analog_filled.gds"
fi

# 3. Stage bevel-safe NW wafer.space v2 + SE DeepAI corner art (gds2_write_timestamps=False)
mv "$RUN/fill/analog_filled.gds" "$RUN/fill/analog_filled_pre_art.gds"
python3 "$REPO/ip/stage_v13_corner_art.py" \
  --input-gds "$RUN/fill/analog_filled_pre_art.gds" \
  --output-gds "$RUN/fill/analog_filled.gds" \
  --ip-root "$REPO/ip" \
  --report-json "$RUN/fill/corner_art_stage.json"

shasum -a 256 "$RUN/chip/pt_chip_top.gds" "$RUN/fill/analog_filled.gds"
