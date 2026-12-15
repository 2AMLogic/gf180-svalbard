#!/usr/bin/env python3
"""Parallel AWS Spot heavylong (32-vCPU, 28,800s cap) / local runner for:
  1) Compiling patched ngspice-47 (KLU + XSPICE + ngspice-diode-charge.patch) when _spot_cache/ngspice-47.tar.gz is staged
  2) Auto-calibrating V11 pt_pll_ring.conly.spice pre-vote VCTRL (|prevote_ppm| <= 40 ppm at 600.18 MHz)
  3) Running all 9 wired_match_v12.py cases (exact v6/v9 bench setup on final wired chip layout at 2,092 and 10,000 bits + swapped controls),
     both remaining run_wrx01_closed_loop.py unforced full-R+C V11 pt_pll_ring cases (2,092-bit swap + 10,000-bit out-of-box),
     and verify_rf_rx_esd.py (23-corner RF-RX-ESD audit) with strict OMP_NUM_THREADS=1 per ngspice process.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
PROJ = REPO / 'projects/programmable_transceiver_platform'
PATCH_FILE = PROJ / 'analog/pads/ngspice-diode-charge.patch'
DIODE_CHECK = PROJ / 'analog/pads/diode_model_check.py'
CACHED_TARBALL = REPO / '_spot_cache/ngspice-47.tar.gz'


def ensure_patched_ngspice() -> Path:
    env_bin = os.environ.get('NGSPICE_BIN')
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    prefix = Path(tempfile.gettempdir()) / 'ngspice-47-diodefix'
    built_bin = prefix / 'bin/ngspice'
    if built_bin.is_file():
        return built_bin

    if not CACHED_TARBALL.is_file():
        found = shutil.which('ngspice')
        if not found:
            raise RuntimeError('No ngspice on PATH and no _spot_cache/ngspice-47.tar.gz staged')
        return Path(found)

    t0 = time.time()
    ncpu = max(1, os.cpu_count() or 8)
    print(f'[spot-suite] Building patched ngspice-47 (KLU + XSPICE + diode-charge patch) with -j{ncpu}...', flush=True)
    bdir = Path(tempfile.mkdtemp(prefix='build-ngspice47-'))
    try:
        subprocess.run(['tar', '-xzf', str(CACHED_TARBALL), '-C', str(bdir)], check=True)
        srcdir = next(bdir.glob('ngspice-*'))
        subprocess.run(['git', 'apply', str(PATCH_FILE)], cwd=srcdir, check=True)
        cfg_cmd = [
            './configure',
            f'--prefix={prefix}',
            '--disable-debug',
            '--enable-klu',
            '--enable-xspice',
            '--without-x',
            '--disable-openmp',
        ]
        subprocess.run(cfg_cmd, cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['make', f'-j{ncpu}'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['make', 'install'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
    finally:
        shutil.rmtree(bdir, ignore_errors=True)

    print(f'[spot-suite] Built {built_bin} in {time.time() - t0:.1f}s; running smoke check...', flush=True)
    chk = subprocess.run([str(built_bin), '-v'], capture_output=True, text=True, check=True)
    print(f'[spot-suite] ngspice -v:\n{chk.stdout.strip()}', flush=True)
    return built_bin


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--max-workers', type=int, default=12)
    ap.add_argument('--only', nargs='*', default=None, help='Optional subset of job names to run')
    args = ap.parse_args()

    t_start = time.time()
    ng_bin = ensure_patched_ngspice()
    base_env = {
        **os.environ,
        'NGSPICE_BIN': str(ng_bin),
        'OMP_NUM_THREADS': '1',
        'OPENBLAS_NUM_THREADS': '1',
    }

    wm_script = REPO / 'scratch/v12/slicer/wrx01/wired_match_v12.py'
    cl_script = REPO / 'scratch/v12/slicer/wrx01/run_wrx01_closed_loop.py'
    esd_script = REPO / 'scratch/v12/ledger-evidence/verify_rf_rx_esd.py'

    wm_cases = [
        'v12_v9max_fe_2k',
        'v12_v9max_fe_10k',
        'v12_v9max_fe_swap_2k',
        'v12_v9max_fe_swap_10k',
        'v12_v9min_fe_2k',
        'v12_v9min_fe_10k',
        'v12_width_max_fe_2k',
        'v12_width_max_fe_10k',
        'v12_width_max_swap_2k',
    ]
    cl_cases = [
        'v12_swapped_neg_ctrl',
        'v12_out_of_box_trim0_10k',
    ]

    want = set(args.only) if args.only else ({'rf_rx_esd'} | set(wm_cases) | set(cl_cases))

    vcal = None
    if any(c in want for c in wm_cases):
        print('[spot-suite] Calibrating V11 pt_pll_ring.conly.spice pre-vote VCTRL...', flush=True)
        cal_proc = subprocess.run(
            [sys.executable, '-u', str(wm_script), '--calibrate-vcal', '--calibrate-only'],
            env=base_env, capture_output=True, text=True,
        )
        print(cal_proc.stdout, end='', flush=True)
        if cal_proc.returncode != 0:
            print(cal_proc.stderr, file=sys.stderr, flush=True)
            raise SystemExit(cal_proc.returncode)
        m = re.search(r'CALIBRATED_VCAL=([0-9.]+)', cal_proc.stdout)
        assert m, f'Missing CALIBRATED_VCAL in:\n{cal_proc.stdout}'
        vcal = float(m.group(1))
        print(f'[spot-suite] Using calibrated V11_CONLY_VCAL = {vcal:.4f} V', flush=True)

    jobs: list[tuple[str, list[str], dict[str, str]]] = []
    if 'rf_rx_esd' in want:
        jobs.append(('rf_rx_esd', [sys.executable, '-u', str(esd_script), '--ngspice', str(ng_bin)], dict(base_env)))
    for c in wm_cases:
        if c in want:
            wdir = Path(tempfile.gettempdir()) / f'wm_work_{c}'
            env_c = {**base_env, 'WM_WORK_DIR': str(wdir)}
            jobs.append((c, [sys.executable, '-u', str(wm_script), f'--vcal={vcal:.4f}', '--skip-prefix', c], env_c))
    for c in cl_cases:
        if c in want:
            wdir = Path(tempfile.gettempdir()) / f'cl_work_{c}'
            env_c = {**base_env, 'WRX01_WORK_DIR': str(wdir)}
            jobs.append((c, [sys.executable, '-u', str(cl_script), c, '--skip-summary'], env_c))

    print(f'[spot-suite] Launching {len(jobs)} jobs across max_workers={args.max_workers}...', flush=True)

    def run_one(name: str, cmd: list[str], env: dict[str, str]):
        t0 = time.time()
        print(f'[START {name}]', flush=True)
        p = subprocess.run(cmd, env=env, capture_output=True, text=True)
        dt = round(time.time() - t0, 1)
        for k in ('WM_WORK_DIR', 'WRX01_WORK_DIR'):
            if k in env:
                shutil.rmtree(env[k], ignore_errors=True)
        if p.returncode != 0:
            print(f'[FAIL {name} after {dt}s]\nSTDOUT:\n{p.stdout[-2000:]}\nSTDERR:\n{p.stderr[-2000:]}', flush=True)
            raise RuntimeError(f'{name} failed with exit {p.returncode}')
        print(f'[DONE {name} in {dt}s]\n{p.stdout.strip()}', flush=True)
        return name, dt

    results = {}
    with ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {ex.submit(run_one, n, cmd, env): n for n, cmd, env in jobs}
        for fut in as_completed(futs):
            name, dt = fut.result()
            results[name] = dt

    if any(c in want for c in wm_cases):
        subprocess.run([sys.executable, '-u', str(wm_script), '--verify-prefixes-only'], env=base_env, check=True)

    out_summary = {
        'ngspice_bin': str(ng_bin),
        'calibrated_v11_conly_vcal_V': vcal,
        'jobs_completed': results,
        'wall_time_s': round(time.time() - t_start, 1),
    }
    out_path = REPO / 'scratch/v12/slicer/wrx01/spot_suite_summary.json'
    out_path.write_text(json.dumps(out_summary, indent=2) + '\n')
    print(f'[spot-suite] ALL {len(results)} JOBS SUCCEEDED in {out_summary["wall_time_s"]}s!', flush=True)


if __name__ == '__main__':
    main()
