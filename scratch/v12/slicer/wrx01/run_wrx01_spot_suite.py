#!/usr/bin/env python3
"""Parallel AWS Spot heavylong (32-vCPU, 28,800s cap) / local runner for:
  1) Compiling patched ngspice-47 (KLU + XSPICE + ngspice-diode-charge.patch, optional 2-stage GCC PGO)
     when _spot_cache/ngspice-47.tar.gz is staged
  2) Running wired_match_v12.py cases (exact v6/v9 bench setup on final wired chip layout at 2,092 and 10,000 bits
     + swapped-polarity negative controls, with optional slow-aimed VCTRL bracket backups)
  3) Running run_wrx01_closed_loop.py unforced full-R+C V11 pt_pll_ring cases with strict OMP_NUM_THREADS=1 per process.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
PROJ = REPO / 'projects/programmable_transceiver_platform'
PATCH_FILE = PROJ / 'analog/pads/ngspice-diode-charge.patch'
CACHED_TARBALL = REPO / '_spot_cache/ngspice-47.tar.gz'


def ensure_patched_ngspice(use_openmp: bool = False, use_pgo: bool = False) -> Path:
    env_bin = os.environ.get('NGSPICE_BIN')
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)

    suffix = ('-omp' if use_openmp else '') + ('-pgo' if use_pgo else '')
    prefix = Path(tempfile.gettempdir()) / f'ngspice-47-diodefix{suffix}'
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
    omp_flag = '--enable-openmp' if use_openmp else '--disable-openmp'
    base_cflags = '-O3 -march=native -DNDEBUG -fno-math-errno -fno-trapping-math'
    print(f'[spot-suite] Building patched ngspice-47 ({base_cflags}, pgo={use_pgo}, KLU + XSPICE + {omp_flag}) with -j{ncpu}...', flush=True)
    bdir = Path(tempfile.mkdtemp(prefix='build-ngspice47-'))
    prof_dir = bdir / 'pgo-prof'
    try:
        subprocess.run(['tar', '-xzf', str(CACHED_TARBALL), '-C', str(bdir)], check=True)
        srcdir = next(bdir.glob('ngspice-*'))
        subprocess.run(['git', 'apply', str(PATCH_FILE)], cwd=srcdir, check=True)

        pgo_ok = False
        if use_pgo and not use_openmp:
            try:
                prof_dir.mkdir(parents=True, exist_ok=True)
                gen_cflags = f'{base_cflags} -fprofile-generate={prof_dir}'
                cfg_gen = [
                    './configure', f'--prefix={prefix}', '--disable-debug',
                    '--enable-klu', '--enable-xspice', '--without-x', omp_flag,
                    f'CFLAGS={gen_cflags}', f'LDFLAGS=-fprofile-generate={prof_dir}',
                ]
                subprocess.run(cfg_gen, cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                subprocess.run(['make', f'-j{ncpu}'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                subprocess.run(['make', 'install'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                # Train PGO for ~15 ns on exact FL_tt_slrc KLU + BSIM3v32 workload
                sys.path.insert(0, str(REPO / 'scratch/v12/slicer/wrx01'))
                import wired_match_v12 as wm12
                train_dir = bdir / 'pgo_train'
                wm12.build_case(train_dir, 'v12_v9max_fe_2k')
                tb_txt = (train_dir / 'tb.cir').read_text().replace('.tran 5p 1.549e-06 0 4p uic', '.tran 5p 1.500e-08 0 4p uic')
                (train_dir / 'tb.cir').write_text(tb_txt)
                subprocess.run([str(built_bin), '-b', '-r', 'tran.raw', '-o', 'tb.log', 'tb.cir'], cwd=train_dir, check=True)
                # Rebuild with profile-use
                subprocess.run(['make', 'clean'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                use_cflags = f'{base_cflags} -fprofile-use={prof_dir} -fprofile-correction'
                cfg_use = [
                    './configure', f'--prefix={prefix}', '--disable-debug',
                    '--enable-klu', '--enable-xspice', '--without-x', omp_flag,
                    f'CFLAGS={use_cflags}', f'LDFLAGS=-fprofile-use={prof_dir}',
                ]
                subprocess.run(cfg_use, cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                subprocess.run(['make', f'-j{ncpu}'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                subprocess.run(['make', 'install'], cwd=srcdir, check=True, stdout=subprocess.DEVNULL)
                pgo_ok = True
                print('[spot-suite] PGO 2-stage build succeeded!', flush=True)
            except Exception as exc:
                print(f'[spot-suite] PGO build fallback ({exc}); building standard -O3...', flush=True)
                subprocess.run(['make', 'clean'], cwd=srcdir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if not pgo_ok:
            cfg_cmd = [
                './configure',
                f'--prefix={prefix}',
                '--disable-debug',
                '--enable-klu',
                '--enable-xspice',
                '--without-x',
                omp_flag,
                f'CFLAGS={base_cflags}',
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
    ap.add_argument('--max-workers', type=int, default=8)
    ap.add_argument('--ngspice-omp-threads', type=int, default=1, help='OpenMP threads per ngspice on isolated AWS EC2 VM (default 1)')
    ap.add_argument('--pgo', action='store_true', help='2-stage GCC Profile-Guided Optimization single-thread build for max single-core Turbo IPC')
    ap.add_argument('--vcal', type=float, default=1.3941, help='Primary V11 BAND=0 KP=4 slow-aimed VCTRL handover calibration (default 1.3941 V)')
    ap.add_argument('--kp5-vcal', type=float, default=1.3937, help='Primary V11 BAND=0 KP=5 slow-aimed VCTRL handover calibration (default 1.3937 V)')
    ap.add_argument('--kp7-vcal', type=float, default=1.3926, help='Primary V11 BAND=0 KP=7 slow-aimed VCTRL handover calibration (default 1.3926 V)')
    ap.add_argument('--bracket-vcals', type=float, nargs='*', default=[], help='Optional KP=4 bracket VCTRL points to run in alt_vcal_<V> subdirs')
    ap.add_argument('--kp5-bracket-vcals', type=float, nargs='*', default=[], help='Optional KP=5 bracket VCTRL points to run in alt_kp5_vcal_<V> subdirs')
    ap.add_argument('--kp7-bracket-vcals', type=float, nargs='*', default=[], help='Optional KP=7 bracket VCTRL points to run in alt_kp7_vcal_<V> subdirs')
    ap.add_argument('--auto-calibrate', action='store_true', help='Re-run VCTRL secant calibration instead of using --vcal')
    ap.add_argument('--only', nargs='*', default=None, help='Optional subset of job names to run')
    args = ap.parse_args()

    t_start = time.time()
    omp_n = max(1, int(args.ngspice_omp_threads))
    ng_bin = ensure_patched_ngspice(use_openmp=(omp_n > 1), use_pgo=args.pgo)
    base_env = {
        **os.environ,
        'NGSPICE_BIN': str(ng_bin),
        'NGSPICE_OMP_THREADS': str(omp_n),
        'OMP_NUM_THREADS': str(omp_n),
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
        'v12_otr31_v9max_fe_2k',
        'v12_otr31_v9max_fe_10k',
        'v12_otr31_v9max_fe_swap_2k',
        'v12_v9ring_cal_max_fe_2k',
        'v12_v9ring_cal_max_fe_10k',
        'v12_v9ring_cal_max_fe_swap_2k',
        'v12_kp5_v9max_fe_2k',
        'v12_kp5_v9max_fe_10k',
        'v12_kp5_v9max_fe_swap_2k',
        'v12_kp5_v9max_fe_swap_10k',
        'v12_kp7_v9max_fe_2k',
        'v12_kp7_v9max_fe_10k',
        'v12_kp7_v9max_fe_swap_2k',
        'v12_kp7_v9max_fe_swap_10k',
        'v12_v9min_fe_2k',
        'v12_v9min_fe_10k',
        'v12_width_max_fe_2k',
        'v12_width_max_fe_10k',
        'v12_width_max_swap_2k',
        'v12_v9ring_max_fe_2k',
        'v12_v9ring_max_fe_10k',
        'v12_v9ring_max_fe_swap_2k',
        'v12_v9ring_max_fe_swap_10k',
    ]
    cl_cases = [
        'v12_swapped_neg_ctrl',
        'v12_out_of_box_trim0_10k',
        'v12_out_of_box_trim0_b0_2k',
        'v12_out_of_box_trim0_b0_10k',
        'v12_swapped_neg_ctrl_b0_2k',
        'v12_out_of_box_trim0_otr16_2k',
        'v12_out_of_box_trim0_otr16_10k',
        'v12_swapped_neg_ctrl_otr16_2k',
        'v12_v6tx_v9max_trim0_otr16_2k',
        'v12_v6tx_v9max_trim0_otr16_10k',
        'v12_v6tx_v9max_swap_otr16_2k',
    ]

    want = set(args.only) if args.only else (set(wm_cases) | set(cl_cases))

    vcal = float(args.vcal)
    if args.auto_calibrate and any(c in want for c in wm_cases):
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
    kp5_vcal = float(args.kp5_vcal)
    kp7_vcal = float(args.kp7_vcal)
    for c in wm_cases:
        if c in want:
            wdir = Path(tempfile.gettempdir()) / f'wm_work_{c}'
            env_c = {**base_env, 'WM_WORK_DIR': str(wdir)}
            if c.startswith('v12_kp7_'):
                cmd_c = [sys.executable, '-u', str(wm_script), f'--vcal={kp7_vcal:.4f}', '--skip-prefix', c]
            elif c.startswith('v12_kp5_'):
                cmd_c = [sys.executable, '-u', str(wm_script), f'--vcal={kp5_vcal:.4f}', '--skip-prefix', c]
            elif c.startswith(('v12_otr31_', 'v12_v9ring_')):
                cmd_c = [sys.executable, '-u', str(wm_script), '--skip-prefix', c]
            else:
                cmd_c = [sys.executable, '-u', str(wm_script), f'--vcal={vcal:.4f}', '--skip-prefix', c]
            jobs.append((c, cmd_c, env_c))
    for bv in args.kp5_bracket_vcals:
        alt_rel = f'scratch/v12/slicer/wrx01/alt_kp5_vcal_{bv:.4f}'
        for c in ('v12_kp5_v9max_fe_2k', 'v12_kp5_v9max_fe_10k', 'v12_kp5_v9max_fe_swap_2k'):
            if c in want:
                tag = f'{c}@{bv:.4f}'
                wdir = Path(tempfile.gettempdir()) / f'wm_work_{c}_{bv:.4f}'
                env_c = {**base_env, 'WM_WORK_DIR': str(wdir)}
                jobs.append((
                    tag,
                    [sys.executable, '-u', str(wm_script), f'--vcal={bv:.4f}', f'--dest-root={alt_rel}', '--skip-prefix', c],
                    env_c,
                ))
    for bv in args.bracket_vcals:
        alt_rel = f'scratch/v12/slicer/wrx01/alt_vcal_{bv:.4f}'
        for c in ('v12_v9max_fe_2k', 'v12_v9max_fe_10k', 'v12_v9max_fe_swap_2k'):
            if c in want:
                tag = f'{c}@{bv:.4f}'
                wdir = Path(tempfile.gettempdir()) / f'wm_work_{c}_{bv:.4f}'
                env_c = {**base_env, 'WM_WORK_DIR': str(wdir)}
                jobs.append((
                    tag,
                    [sys.executable, '-u', str(wm_script), f'--vcal={bv:.4f}', f'--dest-root={alt_rel}', '--skip-prefix', c],
                    env_c,
                ))
    for bv in args.kp7_bracket_vcals:
        alt_rel = f'scratch/v12/slicer/wrx01/alt_kp7_vcal_{bv:.4f}'
        for c in ('v12_kp7_v9max_fe_2k', 'v12_kp7_v9max_fe_10k', 'v12_kp7_v9max_fe_swap_2k'):
            if c in want:
                tag = f'{c}@{bv:.4f}'
                wdir = Path(tempfile.gettempdir()) / f'wm_work_{c}_{bv:.4f}'
                env_c = {**base_env, 'WM_WORK_DIR': str(wdir)}
                jobs.append((
                    tag,
                    [sys.executable, '-u', str(wm_script), f'--vcal={bv:.4f}', f'--dest-root={alt_rel}', '--skip-prefix', c],
                    env_c,
                ))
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
            err_tail = (p.stdout[-1500:] + '\n' + p.stderr[-1500:]).strip()
            print(f'[FAIL {name} after {dt}s]\n{err_tail}', flush=True)
            return name, dt, False, err_tail[-800:]
        print(f'[DONE {name} in {dt}s]\n{p.stdout.strip()}', flush=True)
        return name, dt, True, ''

    results = {}
    failures = {}
    with ThreadPoolExecutor(max_workers=args.max_workers) as ex:
        futs = {ex.submit(run_one, n, cmd, env): n for n, cmd, env in jobs}
        for fut in as_completed(futs):
            name, dt, ok, err_msg = fut.result()
            if ok:
                results[name] = dt
            else:
                failures[name] = {'runtime_s': dt, 'error': err_msg}

    verified_roots = []
    candidate_roots = (
        ['scratch/v12/slicer/wrx01']
        + [f'scratch/v12/slicer/wrx01/alt_vcal_{bv:.4f}' for bv in args.bracket_vcals]
        + [f'scratch/v12/slicer/wrx01/alt_kp5_vcal_{bv:.4f}' for bv in args.kp5_bracket_vcals]
        + [f'scratch/v12/slicer/wrx01/alt_kp7_vcal_{bv:.4f}' for bv in args.kp7_bracket_vcals]
    )
    for rrel in candidate_roots:
        rdir = REPO / rrel
        has_pair = any(
            (rdir / f'{pfx}_2k/events.npz').exists() and (rdir / f'{pfx}_10k/events.npz').exists()
            for pfx in ('v12_v9max_fe', 'v12_otr31_v9max_fe', 'v12_v9ring_cal_max_fe', 'v12_kp5_v9max_fe', 'v12_kp7_v9max_fe', 'v12_v9ring_max_fe')
        )
        if has_pair:
            vp = subprocess.run([sys.executable, '-u', str(wm_script), f'--dest-root={rrel}', '--verify-prefixes-only'], env=base_env)
            if vp.returncode == 0:
                verified_roots.append(rrel)

    out_summary = {
        'ngspice_bin': str(ng_bin),
        'primary_v11_conly_vcal_V': vcal,
        'primary_v11_conly_kp7_vcal_V': kp7_vcal,
        'bracket_vcals_V': args.bracket_vcals,
        'kp7_bracket_vcals_V': args.kp7_bracket_vcals,
        'jobs_completed': results,
        'jobs_failed': failures,
        'verified_prefix_roots': verified_roots,
        'wall_time_s': round(time.time() - t_start, 1),
    }
    out_path = REPO / 'scratch/v12/slicer/wrx01/spot_suite_summary.json'
    out_path.write_text(json.dumps(out_summary, indent=2) + '\n')

    if not results:
        raise SystemExit('All jobs failed in run_wrx01_spot_suite.py')

    print(f'[spot-suite] Completed {len(results)} jobs (failed={len(failures)}, verified_roots={verified_roots}) in {out_summary["wall_time_s"]}s!', flush=True)


if __name__ == '__main__':
    main()
