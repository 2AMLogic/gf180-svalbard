# V13 corner chip-art staging

`ip/stage_v13_corner_art.py` inserts the vendored NW `gf180_chip_art__wafer_space_v2_171`
and SE `gf180_chip_art__deepai_166` macros into a filled `pt_chip_top.gds`
(for `pt_rf-v13` / `pt_wired-v13`):

```
python3 ip/stage_v13_corner_art.py --input-gds <filled pt_chip_top.gds> \
    --output-gds <out.gds> --report-json <report.json>
```

- Non-COMP fill tiles inside each macro's PMNDMY (152/5) staircase, grown by 6.2 um
  (METAL*_FILL, DMn.8) or 8.2 um (POLY2_FILL, DPF.19), are removed **per placement**:
  affected array elements get a private clipped copy of the fill cell; shared fill
  cells are never modified. `COMP_FILL` is preserved.
- The script re-reads its output and exits non-zero unless (a) non-COMP fill area inside
  the guards is 0 and (b) output XOR input outside the pockets is 0 on every layer; both
  numbers are recorded under `verification` in the report.
- Regression test (needs `klayout` in a venv): `python3 -I ip/test_stage_v13_corner_art.py`.

Status: the staging logic is verified on synthetic layouts only. DRC/overlap evidence for
the macros themselves is **not** vendored here, and the stager has not yet been run on a
real filled `pt_chip_top.gds`; run it and the full signoff before relying on its output.
