"""Synthetic references exercise selection and parentless clean-checkout verification. Never write into the source tree."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import eco_route


class ManifestTest(unittest.TestCase):
    def test_selection(self):
        for chip, original in eco_route.REFERENCES.copy().items():
            for suffix in ('-v11.sha256', '-v12.sha256'):
                with self.subTest(chip=chip, suffix=suffix), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    ref = root / original.name
                    ref.write_bytes(original.read_bytes())
                    candidate = root / (ref.stem + suffix)
                    run = root / 'eco.sha256'
                    changed = set(eco_route.STREAMS)
                    if chip == 'rf':
                        changed.update(['obs/unfilled.json', 'obs/filled.json'])

                    def modify(names):
                        return b''.join(b'0' * 64 + row[64:] if row[66:].decode().strip() in names else row
                                        for row in ref.read_bytes().splitlines(keepends=True))

                    with patch.dict(eco_route.REFERENCES, {chip: ref}):
                        run.write_bytes(ref.read_bytes())
                        self.assertEqual(eco_route.reviewed_manifest(run, chip), ref)
                        valid = modify(changed)
                        run.write_bytes(valid)
                        self.assertRaises(ValueError, eco_route.reviewed_manifest, run, chip)
                        candidate.write_bytes(valid)
                        self.assertEqual(eco_route.reviewed_manifest(run, chip), candidate)
                        for invalid in [modify(changed | {'route/routed.def'}), modify({'chip/pt_chip_top.gds'}),
                                        valid[:-2], valid + b'\n', valid.replace(b'0'*64, b'z'*64),
                                        valid.replace(b'chip/pt_chip_top.gds', b'chip/other.gds')]:
                            run.write_bytes(invalid)
                            self.assertRaises(ValueError, eco_route.reviewed_manifest, run, chip)
                            candidate.write_bytes(invalid)
                            self.assertRaises(ValueError, eco_route.reviewed_manifest, run, chip)
                            candidate.write_bytes(valid)

    def test_check_without_obs_parent(self):
        for chip in ('rf', 'wired'):
            with self.subTest(chip=chip), TemporaryDirectory() as tmp:
                root = Path(tmp)
                def_bytes = b'VERSION 5.8 ;\nDESIGN pt_chip_top ;\nEND DESIGN\n'
                rpt_bytes = (
                    b'violation type: Metal Spacing\n\tsrcs: net:RFA_I_P\n\tbbox = (1.0, 2.0) - (3.0, 4.0) on Layer 2\n'
                    if chip == 'rf'
                    else b'violation type: Metal Spacing\n\tsrcs: net:WIRE_CK\n\tbbox = (1.0, 2.0) - (3.0, 4.0) on Layer 3\n'
                )
                gds_v9 = b'v9-gds'
                gds_v12 = b'v12-gds'
                fill_v9 = b'v9-fill'
                fill_v12 = b'v12-fill'
                parent_missing = '0' * 64

                def h(b):
                    return hashlib.sha256(b).hexdigest()

                base_rows = [
                    f'{h(def_bytes)}  route/routed.def\n',
                    f'{h(rpt_bytes)}  route/drt.rpt\n',
                    f'{h(gds_v9)}  chip/pt_chip_top.gds\n',
                    f'{h(fill_v9)}  fill/analog_filled.gds\n',
                    f'{parent_missing}  obs/parent/routed.def\n',
                ]
                v12_rows = [
                    f'{h(def_bytes)}  route/routed.def\n',
                    f'{h(rpt_bytes)}  route/drt.rpt\n',
                    f'{h(gds_v12)}  chip/pt_chip_top.gds\n',
                    f'{h(fill_v12)}  fill/analog_filled.gds\n',
                    f'{parent_missing}  obs/parent/routed.def\n',
                ]
                if chip == 'rf':
                    base_rows += [f'{"a"*64}  obs/unfilled.json\n', f'{"b"*64}  obs/filled.json\n']
                    v12_rows += [f'{"c"*64}  obs/unfilled.json\n', f'{"d"*64}  obs/filled.json\n']

                eco_dir = root / 'eco_refs'
                eco_dir.mkdir()
                ref = eco_dir / f'{chip}.sha256'
                ref_v12 = eco_dir / f'{chip}-v12.sha256'
                ref.write_text(''.join(base_rows))
                ref_v12.write_text(''.join(v12_rows))

                run_dir = root / 'run'
                (run_dir / 'route').mkdir(parents=True)
                (run_dir / 'chip').mkdir()
                (run_dir / 'route/routed.def').write_bytes(def_bytes)
                (run_dir / 'route/drt.rpt').write_bytes(rpt_bytes)
                (run_dir / 'chip/pt_chip_top.gds').write_bytes(gds_v12)
                (run_dir / 'route/eco.sha256').write_bytes(ref_v12.read_bytes())

                with patch.dict(eco_route.REFERENCES, {chip: ref}):
                    res = eco_route.check(run_dir, chip)
                    self.assertTrue(all(res['gates'].values()))
                    self.assertEqual(res['counts']['drt']['violations'], 1)

                    # Negative control: corrupt routed.def must fail even without obs/parent
                    (run_dir / 'route/routed.def').write_bytes(def_bytes + b'corrupt\n')
                    self.assertRaises(ValueError, eco_route.check, run_dir, chip)


if __name__ == '__main__':
    unittest.main()
