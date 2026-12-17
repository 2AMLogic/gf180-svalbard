#!/usr/bin/env python3
"""AWS Batch `sim` 4-Shard Dispatcher for `pt_rf-v14` Clean-Room Second-Person SPICE Verification.

Shards:
  - `s0`: `pt_pll_ring` `85 C` & `110 C` `105 s` static-LOCK hold + negative controls + `TT/27C` & `SS/85C` 640 MHz cold/restart A/B
  - `s1`: `pt_pll_ring` `FF/85C` & `FF/-10C` 640 MHz cold/restart A/B
  - `s2`: `CNV-09` `R3` `(1,1)` multi-corner physical-rail loopback A/B (`pt_rf-v14` vs `pt_rf-v12` & `pt_rf-v11`)
  - `s3`: Monolithic 110k-element `R5` RX chain physical-rail A/B clocked by `v14_chip_pt_pll_ring` vs `v12_chip_pt_pll_ring`
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent


def main() -> None:
    single_r5 = [
        f's3_1_{v}_{tl}_{st}'
        for v in ('v14', 'v12')
        for tl in ('max_tlef', 'nom_tlef')
        for st in ('plus', 'minus', 'mute')
    ]
    ap = argparse.ArgumentParser()
    ap.add_argument(
        '--shard',
        required=True,
        choices=[
            's0', 's0_lock', 's0_lock_a', 's0_lock_b', 's0_lock_1', 's0_lock_2', 's0_lock_3', 's0_tt', 's0_ss', 's1', 's1_ff85', 's1_ffm10',
            's2', 's2a', 's2b', 's2c', 's2d',
            's3', 's3a', 's3b', 's3_p0', 's3_p1', 's3_p2', 's3_p3', 's3_p4', 's3_p5',
            *single_r5,
        ],
    )
    ap.add_argument('--out', default=str(EVID_DIR / 'shard_out.json'))
    args = ap.parse_args()

    phys_cores = max(2, min(8, (os.cpu_count() or 4) // 2))
    env = os.environ.copy()
    env['OPENBLAS_NUM_THREADS'] = '1'
    if args.shard.startswith('s3_1_'):
        # 1 heavy R5 deck x all 8 physical OpenMP BSIM3 threads + uncontended 24 MB L3 cache on remote AWS instance
        workers = '1'
        nthr = str(phys_cores)
        env['OMP_NUM_THREADS'] = nthr
        env['V14_NGSPICE_THREADS'] = nthr
    elif args.shard.startswith('s3_p'):
        # 2 heavy R5 decks x 4 OpenMP BSIM3 threads = 8 physical cores on remote AWS batch instance
        workers = '2'
        nthr = str(max(1, phys_cores // 2))
        env['OMP_NUM_THREADS'] = nthr
        env['V14_NGSPICE_THREADS'] = nthr
    else:
        workers = str(phys_cores)
        env['OMP_NUM_THREADS'] = '1'
        env['V14_NGSPICE_THREADS'] = '1'

    if args.shard in ('s0', 's0_lock', 's0_lock_a', 's0_lock_b', 's0_lock_1', 's0_lock_2', 's0_lock_3', 's0_tt', 's0_ss', 's1', 's1_ff85', 's1_ffm10'):
        target = HERE / 'run_pll_ring_v14_rf_640mhz_and_static_lock_audit.py'
    else:
        target = HERE / 'run_final_chip_rf_v14_r3_r5_second_person_rerun.py'

    cmd = [sys.executable, str(target), '--shard', args.shard, '--shard-out', args.out, '--workers', workers]
    print(f'[AWS_SHARD_DISPATCH] shard={args.shard} workers={workers} omp={env["OMP_NUM_THREADS"]} cmd={cmd}', flush=True)
    subprocess.run(cmd, env=env, check=True)


if __name__ == '__main__':
    main()
