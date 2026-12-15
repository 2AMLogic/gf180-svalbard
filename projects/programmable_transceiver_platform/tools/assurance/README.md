# Physical assurance auditors (GF180MCU 5LM)

Standalone, read-only physical ERC for `pt_rf` / `pt_wired`: foundry lifetime electromigration on every supply hook
joint and switched rail, and whole-die well-tap coverage. Nothing here edits `integration/` or `analog/`: both tools
read their recorded outputs and report; a finding that contradicts a `killers/` baseline goes to the risk register, it
never relaxes an erratum.

| tool | question | geometry source | needs |
|---|---|---|---|
| `audit_dc_em.py` | does every supply hook joint and rail carry its `pin_currents.json` current within the DRM 14.2 continuous DC limit, and if not, what duty cycle / derating is safe? | recorded `k2_<chip>_ir.json` of `integration/killers/k2_hookir.py` (+ optional `--rail-geometry`) | python3 only |
| `audit_whole_die_wells.py` | does 100 % of merged `NWELL U DNWELL` hold an Ntap and 100 % of isolated `LVPWELL`-in-`DNWELL` pockets a Ptap, across the whole flattened die? | the GDS itself (`klayout.db` booleans) | `klayout` in a venv |
| `layer_map.py` | which layer numbers? | the repo's own maps (four of them, cross-checked) | python3 only |

## Setup (never a host-wide install)

```sh
uv venv .venv --python 3.12 && uv pip install --python .venv klayout pytest pytest-xdist   # at the repo root (.venv/ is gitignored)
.venv/bin/python -m pytest -n 0 projects/programmable_transceiver_platform/tools/assurance/tests
```

The well-tap tests skip (with a reason) when `klayout.db` is not importable; the EM and layer-map tests are pure python.

## `audit_dc_em.py`: continuous DC EM and switched-rail bottleneck

```sh
python3 audit_dc_em.py --chip rf     [--temp 85|110|125] [--out report.json]
python3 audit_dc_em.py --chip wired  --rail-geometry crossings.json --out report.json
python3 audit_dc_em.py --show-limits
```

Inputs (defaults under `projects/programmable_transceiver_platform/`, overridable with `--pin-currents` / `--k2-ir`):
`integration/chips/<chip>/pin_currents.json` and the v11 `scratch/v11/{rf/kchecks,k-wired}/supply/k2_<chip>_ir.json`.

* **Hook joints** join on `inst.pin`: `dc_cap_mA = joint_cuts x mA_per_cut + sqrt(direct_um2) x mA_per_um[Metal1..4]`.
  The metal term is `k2_hookir.py`'s own joint model (a wire end on a strap carries about its width), taken at the
  Metal1-4 row because the k2 report does not name the layer (never the Metal5 row); the cut term is exact because Via1-5
  share one DRM row. Rated on `avg_ma`; `avg_and_rms` rows add `rms_utilization` for Joule heating. Pins the k2 report
  has no joint for are listed under `not_audited`, never rated.
* **Switched / high-current rails** (`RAIL_*`, `VREG_*`, `VDD_LO`, `RF_TX_P/N`, `WIRE_TX_P/N`): the k2 report covers VDD/VSS
  hook pins only, so a narrow crossing is given explicitly: `--rail-geometry` is a JSON list of
  `{"net", "layer": "Metal1".."Metal5", "width_um", "where", ["current_ma"]}`; without `current_ma` the rail current is the
  larger of the sums of the net's source pins (`VISL`, `VOUT*`) and its loads in `pin_currents.json`. Every `RAIL_*` net
  without a segment is reported at its sizing-rule design point (`island_trunks.py` `J_TARGET`, 1 mA/um drawn) - a design
  point, not as-drawn geometry.
* Per row: `utilization`, `derate_factor = min(1, dc_cap / I)`, `continuous_safe_mA = dc_cap`,
  `max_safe_duty_cycle = min(1, dc_cap / I)` (a duty-cycled current is rated on its time average, the DRM's own
  definition of the DC limit). A `RAIL_*` net is a switched island output and may run duty-limited (`duty_cycle_limited`);
  every other net is continuous when on, so over limit is a plain FAIL.
* Known limit of the model: `sqrt(overlap area)` is the k2 effective width, not a measured minimum width; a long thin
  overlap is over-rated. A per-layer geometric audit of the GDS is the follow-up if a rail needs it.

### Limits (every value from DRM 14.2, unidirectional, T0.1 > 100k h)

| element | DRM 14.2 row | 85 C | **110 C** | 125 C |
|---|---|---|---|---|
| Metal1-4 | T14.3 "Metal 1-Top Metal - 1" | 2.09 | **1.0** mA/um | 0.67 |
| Metal5 | T14.3 "MetalTop (11kA thick)" | 4.5 | **2.2** mA/um | 1.5 |
| Via1-5, 0.26 um | T14.4 "Via1/2/3/4/5 (Top via size = 0.26um)" | 0.58 | **0.28** mA/cut | 0.18 |

`drm_14_2_limits.json` holds the full fetched tables (both directions, all top-metal thicknesses), the URL and the fetch
date. Metal5 is the 11 kA top metal of gf180mcuD (nodeinfo `MIM_2P0/METAL5`, tech LEF `THICKNESS 1.19`), the row
`analog/pads/strap_capacity.py` and `verification/core_bias_routing/supply_ir.py` already use; 125 C is what the tech LEF
`DCCURRENTDENSITY` encodes.

**Flags - in circulation, not supported by DRM 14.2 for this stack, not used:** `0.40 mA/cut` for Via1..3 (T14.4 has one
via row: 0.28 unidirectional / 0.42 bi-directional at 110 C), `0.60 mA/cut` for Via4 (no Via4-specific row), `2.4 mA/um`
for Metal5 (the 6 kA bi-directional row; this top metal is 11 kA and unidirectional). The sourced values are the smaller
ones. `k2_hookir.py`'s `5.6 mA/cut` / `20.9 mA/um` are the 85 C values x 10 for short-life bench operation, not lifetime.

Exit 0 PASS, 1 FAIL, 2 usage error.

## `audit_whole_die_wells.py`: whole-die well-tap coverage

```sh
python3 audit_whole_die_wells.py <chip-or-macro.gds> --top <cell> [--out report.json] [--max-findings N]
```

Flattens the top cell (every instance, every level, top-level shapes) and, with `klayout.db` booleans, requires
`NWELL U DNWELL` merged tubs to overlap an Ntap (`COMP & NPLUS & CONTACT`) and `(LVPWELL & DNWELL) - NWELL` pockets to
overlap a Ptap (`COMP & PPLUS & CONTACT`). LVPWELL outside DNWELL is the global substrate, not a pocket; N+ / P+ without a
CONTACT is not a tap; a tap that only abuts the well edge does not count. `run_k8.py` scans each direct child of
`pt_chip_top` on its own and only NWELL polygons that hold PMOS, so a well without PMOS (field, resistor, decap, guard
ring, top-level filler) and a tub whose tap sits in another instance are never rated there; here they are. Nothing is
waived: the PAD-18 `pad_wirepad` auto-bulk wells that `run_k8.py` allows by cell name appear as findings if a revision
has them uncontacted, for a human to reconcile.

Layer numbers come from `layer_map.py`, which reads the repo's existing maps without importing them
(`integration/signoff/precheck/cup_audit.py` `LAYERS`, `verification/digital_hardening/decap/gen_decap.py` `L`,
`integration/killers/run_k8.py` `KL_SCAN_CODE`, `integration/killers/k2_hookir.py` `MET`/`VIA`) and refuses to run if two
of them disagree. `--top` defaults to the single top cell and is mandatory when the layout has several.

A full-die run is memory heavy (the chip GDS is not in the repo): run it on batch compute, or per macro as below.
Exit 0 PASS (100 % / 100 %), 1 FAIL, 2 usage / environment error.

## Recorded runs

`recorded/` and `RECORDED.md`: the commands, inputs and outputs of the v11 inputs for both chips and of eleven real
macro GDS, with the findings that touch the `killers/` baselines.
