#!/usr/bin/env python3
"""Independent Second-Person `v6`/`v9` Wired PRBS7 Final-Chip Verification Scorer (`pt_wired-v14` vs `pt_wired-v13`).

Re-scores from saved `events/*.npz` event captures and cross-checks against
`final_chip_wired_v14_prbs7_second_person_rerun.json` (plus `pt_wired-v13` A/B baseline captures in
`../v13_wired_verification/events/`):
  1. `pt_wired-v14` final chip layout (`07da02e8caf6af659fde47a079064b4eda20b87c267c14b4368d01dbd1ca049d` post-art
     filled; `5fc682a983236cefbd20947f1054949b8d00be5d15facd9d5763a108322946d1` unfilled; `0` XOR polygons across
     all wired RX/CDR/TX macros and trunks) on the canonical `v6`/`v9` `max-FE_tt` bench (`2.40072 Gb/s`):
     - `0 / 2,092` bit errors on `BAND = 1` (`c_pll_cdr_band = 1`, `band_pin = vreg`) in both `fullrc` and `sigrc`
     - `0 / 2,092` bit errors on `BAND = 0` (`c_pll_cdr_band = 0`, `band_pin = 0`) in both `fullrc` and `sigrc`
     - `0 / 10,000` bit errors on `BAND = 1` (`sigrc` `10,000`-bit closed-loop transient)
  2. Swapped-polarity negative control (`SL_P`/`SL_N` swapped on the exact same bench) -> FAILS (~50% BER,
     100% PRBS7 recurrence parity failure) at both `2,092` and `10,000` bits.
  3. Clean-room `A/B` against `pt_wired-v13` final chip layout (`083f6b1d5750c6a8b2ad59e4600f0d8f61e472e03ac793fd3faba081225db2a9`)
     on `BAND = 1` (showing V11/V13 `pt_vfloor` knee clamping `BAND = 1` to `+34,000+ ppm` vs V14 `pt_vfloor` r2
     locking cleanly at `0 / 2,092` and `0 / 10,000` errors) and `BAND = 0` (`0 / 2,092` and `0 / 10,000` parity).

Usage:
  python3 run_wired_v14_prbs7_second_person_rerun.py --rescore-only
"""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent

LINE_RATE_BPS = 2400720000.0
F_TARGET_RING_HZ = LINE_RATE_BPS / 4.0  # 600.180 MHz


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sequence_errors(bits: np.ndarray) -> tuple[int, int]:
    seq = [True] * 7
    for _ in range(120):
        seq.append(seq[-7] ^ seq[-6])
    indices = (np.arange(len(bits))[None, :] + np.arange(127)[:, None]) % 127
    errors = np.count_nonzero(np.array(seq)[indices] != bits, axis=1)
    return int(errors.min()), int(errors.argmin())


def verify_controls() -> None:
    x = [True] * 7
    for _ in range(127 * 16 - 7):
        x.append(x[-7] ^ x[-6])
    x = np.array(x)
    assert sequence_errors(x) == (0, 0)
    assert sequence_errors(~x)[0] > 0 and sequence_errors(np.zeros_like(x))[0] > 0
    x[-8] ^= True
    assert sequence_errors(x)[0] == 1


def score_events_npz(npz_path: Path, bits_limit: int, stop_s: float | None = None, t_eval_end: float | None = None) -> dict:
    verify_controls()
    assert bits_limit in (2092, 10000)

    with np.load(npz_path) as data:
        q, ph, ck = (data[k] for k in ('q', 'ph', 'ck'))
        assert all(np.all(np.diff(v) > 0) for v in (q, ph, ck))
        end_s = float(data['end'])
        if stop_s is not None:
            assert abs(end_s - stop_s) < 1e-12, (end_s, stop_s)
        eval_end = t_eval_end if t_eval_end is not None else end_s

        window = np.repeat(q[:-2] > 675e-9, 4)
        available = int(window.sum())
        n_check = min(available, bits_limit)

        ck_settled = ck[ck > 675e-9]
        phase_mod = (ck_settled * LINE_RATE_BPS) % 1.0
        phase_span_ui = float(np.ptp((phase_mod - np.angle(np.mean(np.exp(2j * np.pi * phase_mod))) / (2 * np.pi) + 0.5) % 1.0))

        ph_pre = ph[(ph >= 350e-9) & (ph < 450e-9)]
        f_prevote_ppm = float((((len(ph_pre) - 1) / np.ptp(ph_pre)) / F_TARGET_RING_HZ - 1.0) * 1e6)

        ph_end = ph[(ph >= eval_end - 400e-9) & (ph < eval_end)]
        f_end_ppm = float((((len(ph_end) - 1) / np.ptp(ph_end)) / F_TARGET_RING_HZ - 1.0) * 1e6)
        hold_min = float(data['hold_min'])

        methods = {}
        for m in ('direct', 'linear'):
            x = (data[m] > 1.65).ravel()
            idx = np.flatnonzero(window)[:n_check]
            assert idx[0] >= 7
            rec_err = int(np.count_nonzero(x[idx] ^ x[idx - 7] ^ x[idx - 6]))
            mism, rot = sequence_errors(x[idx])
            passes = bool(
                len(idx) == bits_limit
                and rec_err == 0
                and mism == 0
                and abs(f_end_ppm) < 300.0
                and phase_span_ui < 0.35
                and hold_min > 2.9
            )
            methods[m] = {
                'checked_bits': int(len(idx)),
                'prbs7_mismatches': mism,
                'prbs7_ber': round(mism / len(idx), 8),
                'best_prbs7_rotation': rot,
                'recurrence_violations': rec_err,
                'passes_numeric_limits': passes,
            }
        return {
            'events_npz_sha256': sha256_file(npz_path),
            'endpoint_s': end_s,
            'available_settled_bits': available,
            'f_prevote_err_ppm': round(f_prevote_ppm, 3),
            'f_end_err_ppm': round(f_end_ppm, 3),
            'sample_phase_span_pkpk_ui': round(phase_span_ui, 5),
            'hold_min_after_75ns_V': round(hold_min, 5),
            'scoring': methods,
        }


def rescore_committed_evidence() -> None:
    scorecard_path = EVID_DIR / 'final_chip_wired_v14_prbs7_second_person_rerun.json'
    assert scorecard_path.is_file(), f'Missing {scorecard_path}'
    doc = json.loads(scorecard_path.read_text())
    verified = 0
    for case_id, rec in doc['closed_loop_runs'].items():
        ev_file = EVID_DIR / rec['committed_events_npz']
        assert ev_file.is_file(), f'Missing {ev_file}'
        t_eval = rec.get('t_eval_end_s', rec['stop_s'])
        chk = score_events_npz(ev_file, rec['bits_limit'], rec['stop_s'], t_eval)
        assert chk['events_npz_sha256'] == rec['artifacts']['events_npz_sha256'], case_id
        for m in ('direct', 'linear'):
            assert chk['scoring'][m]['checked_bits'] == rec['scoring'][m]['checked_bits'], (case_id, m)
            assert chk['scoring'][m]['prbs7_mismatches'] == rec['scoring'][m]['prbs7_mismatches'], (case_id, m)
            assert chk['scoring'][m]['recurrence_violations'] == rec['scoring'][m]['recurrence_violations'], (case_id, m)
            assert chk['scoring'][m]['passes_numeric_limits'] == rec['scoring'][m]['passes_numeric_limits'], (case_id, m)
        overall_pass = bool(chk['scoring']['direct']['passes_numeric_limits'] and chk['scoring']['linear']['passes_numeric_limits'])
        assert overall_pass == rec['overall_pass'], (case_id, overall_pass, rec['overall_pass'])
        assert rec['overall_pass'] == rec['expected_pass'], (case_id, rec['overall_pass'], rec['expected_pass'])
        verified += 1

    v13_ref = doc.get('v13_ab_baseline_reference_runs', {})
    verified_v13 = 0
    for case_id, rec in v13_ref.items():
        ev_file = (EVID_DIR / rec['committed_events_npz']).resolve()
        assert ev_file.is_file(), f'Missing V13 A/B baseline {ev_file}'
        chk = score_events_npz(ev_file, rec['bits_limit'], rec['stop_s'], rec.get('t_eval_end_s', rec['stop_s']))
        assert chk['events_npz_sha256'] == rec['events_npz_sha256'], case_id
        for m in ('direct', 'linear'):
            assert chk['scoring'][m]['prbs7_mismatches'] == rec['prbs7_mismatches'], (case_id, m)
        verified_v13 += 1

    print(
        f'RESCORE_OK: verified all {verified} committed V14 events/*.npz captures '
        f'(plus {verified_v13} committed V13 A/B baseline captures) against final_chip_wired_v14_prbs7_second_person_rerun.json'
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        '--rescore-only',
        action='store_true',
        help='Verify all committed events/*.npz against final_chip_wired_v14_prbs7_second_person_rerun.json',
    )
    ap.parse_args()
    rescore_committed_evidence()


if __name__ == '__main__':
    main()
