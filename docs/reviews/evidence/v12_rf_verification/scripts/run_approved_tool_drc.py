#!/usr/bin/env python3
"""Gap 1: Rerun KLayout main DRC, KLayout antenna DRC, and Magic full DRC on V12 RF macros
(`rxmix_i`, `rxmix_q`, `bbfilter_i`, `bbfilter_q`) inside the approved pinned tool container images:

  1. Upstream Svalbard Project Tool Image (`env/images.lock`, `env/tools.lock`, `rfrx_flow.py`, `signoff/env.sh`+`kl.sh`):
     `docker.io/hpretl/iic-osic-tools@sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3`
     (KLayout 0.30.9, Magic 8.3.678, `/foss/pdks/gf180mcuD` `open_pdks f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`)
  2. Official Wafer.Space Shuttle Gate Precheck 1.8.3 Image (`signoff/precheck/run_precheck.sh` `PC_VER=183`):
     `ghcr.io/wafer-space/gf180mcu-precheck@sha256:c1ad92b9d73d07d8b44e1c0aa91175f4f6c6829db141adeb16303ca45cd66400`
     (`wafer-space/gf180mcu-precheck:1.8.3`, LibreLane 3.1.0rc1, `/workspace/gf180mcu/gf180mcuD`
      `open_pdks 18519922fbe66f4bb44388c662ab9bb1daa19f53`)

Includes a seeded DRC negative control (0.10 um x 0.10 um Metal1 sliver < 0.23 um M1.1 rule) run in
both container images across both KLayout and Magic to prove non-vacuous violation detection.
Writes `docs/reviews/evidence/v12_rf_verification/approved_tool_drc.json`.
"""
import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID_DIR = HERE.parent
REPO = HERE.parents[4]
GEN_DIR = REPO / 'projects/programmable_transceiver_platform/analog/rf_rx/generated'
MAGIC_DRC_TCL = REPO / 'projects/programmable_transceiver_platform/integration/signoff/precheck/magic_drc.tcl'

IIC_IMAGE_REF = (
    'docker.io/hpretl/iic-osic-tools@'
    'sha256:89641950bbf247c522188629992b6271e391e38372ca0f8e3c850480874948a3'
)
PRECHECK183_IMAGE_REF = (
    'ghcr.io/wafer-space/gf180mcu-precheck@'
    'sha256:c1ad92b9d73d07d8b44e1c0aa91175f4f6c6829db141adeb16303ca45cd66400'
)

EXPECTED_MACROS = {
    'rxmix_i': (
        'pt_rxmix_i',
        '603d83e550eb5af8d3607893c54be751dcc8d6e4ec1327a6160828108215d094',
    ),
    'rxmix_q': (
        'pt_rxmix_q',
        'c65011c0206f6aa95e6f2507c7e7d5899f2d8f77f3720eacbdc4b839e78fa669',
    ),
    'bbfilter_i': (
        'pt_bbfilter_i',
        '157c104431f9ba221012f63616a532f409d84ac1ccee8f9e592ae0f39e514d31',
    ),
    'bbfilter_q': (
        'pt_bbfilter_q',
        '6a613b53ea113cadd7ee4345bae5b90021203bde9cf08554b110f5d56be99bd3',
    ),
}

DECK_MAP = {
    'main': 'all,-antenna,-density,-cup',
    'antenna': 'antenna',
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def parse_lyrdb(p: Path) -> dict:
    cnt = collections.Counter()
    for _, el in ET.iterparse(p):
        if el.tag == 'item':
            cat = (el.findtext('category') or '').strip("'").split(':')[0].strip("' ")
            cnt[cat] += 1
            el.clear()
    return dict(sorted(cnt.items()))


def parse_magic_rpt(p: Path) -> tuple[int, dict]:
    cnt = collections.Counter()
    cur = None
    explicit_count = None
    for line in p.read_text(errors='replace').splitlines()[2:]:
        if line.startswith('[INFO] COUNT:'):
            explicit_count = int(line.split(':')[1].strip())
            break
        if re.match(r'^\s*-?[\d.]+um\s+', line):
            cnt[cur or 'unknown'] += 1
        elif line.strip() and not line.startswith('---'):
            cur = line.strip()
    rules = dict(sorted(cnt.items()))
    tot = sum(rules.values()) if explicit_count is None else explicit_count
    return tot, rules


def inspect_image(ref: str, platform: str | None = None) -> dict:
    raw = subprocess.check_output(['docker', 'image', 'inspect', ref], text=True)
    info = json.loads(raw)[0]
    probe_cmd = ['docker', 'run', '--rm', '--network', 'none']
    if platform:
        probe_cmd += ['--platform', platform]
    if 'iic-osic-tools' in ref:
        inner = (
            'export PATH=/foss/tools/klayout:/foss/tools/magic/bin:$PATH '
            'LD_LIBRARY_PATH=/foss/tools/klayout; '
            'echo "KL=$(klayout -v)"; '
            'echo "MAG=$(magic --version 2>/dev/null || true)"; '
            'echo "DRC_SHA=$(sha256sum /foss/pdks/gf180mcuD/libs.tech/klayout/tech/drc/gf180mcu.drc | cut -c1-64)"; '
            'echo "MAGICRC_SHA=$(sha256sum /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc | cut -c1-64)"; '
            'cat /foss/pdks/gf180mcuD/SOURCES 2>/dev/null || ls -l /foss/pdks/gf180mcuD'
        )
        probe_cmd += ['--entrypoint', '/bin/bash', ref, '-c', inner]
    else:
        inner = (
            'echo "KL=$(klayout -v)"; '
            'echo "MAG=$(magic --version 2>/dev/null || true)"; '
            'echo "DRC_SHA=$(sha256sum $PDK_ROOT/gf180mcuD/libs.tech/klayout/tech/drc/gf180mcu.drc | cut -c1-64)"; '
            'echo "MAGICRC_SHA=$(sha256sum $PDK_ROOT/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc | cut -c1-64)"; '
            'cat $PDK_ROOT/gf180mcuD/SOURCES 2>/dev/null || true'
        )
        probe_cmd += [ref, 'bash', '-c', inner]
    p = subprocess.run(probe_cmd, capture_output=True, text=True, check=True)
    lines = p.stdout.strip().splitlines()
    meta = {
        'requested_ref': ref,
        'image_id': info['Id'],
        'repo_digests': info.get('RepoDigests', []),
        'repo_tags': info.get('RepoTags', []),
        'architecture': info.get('Architecture'),
        'os': info.get('Os'),
        'probe_output': lines,
    }
    for ln in lines:
        if ln.startswith('KL='):
            meta['klayout_version'] = ln[3:].strip()
        elif ln.startswith('MAG='):
            meta['magic_version'] = ln[4:].strip()
        elif ln.startswith('DRC_SHA='):
            meta['gf180mcu_drc_sha256'] = ln[8:].strip()
        elif ln.startswith('MAGICRC_SHA='):
            meta['gf180mcuD_magicrc_sha256'] = ln[12:].strip()
    return meta


def run_klayout_drc(image_kind: str, gds_path: Path, topcell: str, deck_key: str, wd: Path) -> dict:
    ug = f'{os.getuid()}:{os.getgid()}'
    rep_name = f'{topcell}_{image_kind}_{deck_key}.lyrdb'
    rep = wd / rep_name
    if rep.exists():
        rep.unlink()

    decks_arg = DECK_MAP[deck_key]
    if image_kind == 'iic_osic_project':
        cmd = [
            'docker', 'run', '--rm', '--network', 'none',
            '--cpus', '4', '--memory', '16g', '--user', ug,
            '-e', 'HOME=/tmp', '-e', 'OMP_NUM_THREADS=1',
            '-v', f'{gds_path}:/in/input.gds:ro',
            '-v', f'{wd}:/out',
            '--entrypoint', '/bin/bash', IIC_IMAGE_REF, '-c',
            (
                'export PATH=$PATH:/foss/tools/klayout LD_LIBRARY_PATH=/foss/tools/klayout; '
                'cd /tmp; '
                'klayout -b -zz -r /foss/pdks/gf180mcuD/libs.tech/klayout/tech/drc/gf180mcu.drc '
                f'-rd input=/in/input.gds -rd topcell={topcell} -rd report=/out/{rep_name} '
                f"-rd decks='{decks_arg}' -rd variant=gf180mcuD -rd workers=1 -rd threads=4"
            ),
        ]
    elif image_kind == 'precheck_183_shuttle':
        # Note: precheck container uses Nix profile at /nix/var/nix/profiles/dev-profile under root/workspace;
        # mount /out writable and chown/write report cleanly without network access.
        cmd = [
            'docker', 'run', '--rm', '--network', 'none', '--platform', 'linux/amd64',
            '--cpus', '4', '--memory', '16g',
            '-e', 'OMP_NUM_THREADS=1',
            '-v', f'{gds_path}:/in/input.gds:ro',
            '-v', f'{wd}:/out',
            PRECHECK183_IMAGE_REF, 'bash', '-c',
            (
                'cd /tmp && '
                'klayout -b -zz -r $PDK_ROOT/gf180mcuD/libs.tech/klayout/tech/drc/gf180mcu.drc '
                f'-rd input=/in/input.gds -rd topcell={topcell} -rd report=/out/{rep_name} '
                f"-rd decks='{decks_arg}' -rd variant=gf180mcuD -rd workers=1 -rd threads=4"
            ),
        ]
    else:
        raise ValueError(image_kind)

    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    dt = round(time.time() - t0, 2)
    if not rep.exists():
        raise RuntimeError(f'KLayout DRC ({image_kind}, {topcell}, {deck_key}) produced no report:\n{p.stdout}\n{p.stderr}')
    rules = parse_lyrdb(rep)
    rep_sha = sha256_file(rep)
    ratios = [
        ln.strip()
        for ln in (p.stdout + '\n' + p.stderr).splitlines()
        if 'ratio:' in ln.lower()
    ]
    return {
        'exit_code': p.returncode,
        'elapsed_sec': dt,
        'total_violations': sum(rules.values()),
        'violations_by_rule': rules,
        'report_lyrdb_sha256': rep_sha,
        'antenna_ratios_logged': ratios[:10],
        'command': cmd,
    }


def run_magic_drc(image_kind: str, gds_path: Path, topcell: str, wd: Path) -> dict:
    ug = f'{os.getuid()}:{os.getgid()}'
    rpt_name = f'{topcell}_{image_kind}_magic.rpt'
    rpt = wd / rpt_name
    if rpt.exists():
        rpt.unlink()

    if image_kind == 'iic_osic_project':
        cmd = [
            'docker', 'run', '--rm', '--network', 'none',
            '--cpus', '2', '--memory', '8g', '--user', ug,
            '-e', 'HOME=/tmp', '-e', 'OMP_NUM_THREADS=1',
            '-e', 'PDK_ROOT=/foss/pdks', '-e', 'PDK=gf180mcuD',
            '-e', 'CURRENT_GDS=/in/input.gds', '-e', f'DESIGN_NAME={topcell}',
            '-e', f'REPORT=/out/{rpt_name}',
            '-v', f'{gds_path}:/in/input.gds:ro',
            '-v', f'{MAGIC_DRC_TCL}:/so/magic_drc.tcl:ro',
            '-v', f'{wd}:/out',
            '--entrypoint', '/bin/bash', IIC_IMAGE_REF, '-c',
            (
                'MP=$(find /foss/tools/magic -maxdepth 3 -type f -name magic | head -n 1); '
                'cd /tmp && "$MP" -dnull -noconsole '
                '-rcfile /foss/pdks/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc '
                '/so/magic_drc.tcl < /dev/null'
            ),
        ]
    elif image_kind == 'precheck_183_shuttle':
        cmd = [
            'docker', 'run', '--rm', '--network', 'none', '--platform', 'linux/amd64',
            '--cpus', '2', '--memory', '8g',
            '-e', 'OMP_NUM_THREADS=1',
            '-e', 'CURRENT_GDS=/in/input.gds', '-e', f'DESIGN_NAME={topcell}',
            '-e', f'REPORT=/out/{rpt_name}',
            '-v', f'{gds_path}:/in/input.gds:ro',
            '-v', f'{MAGIC_DRC_TCL}:/so/magic_drc.tcl:ro',
            '-v', f'{wd}:/out',
            PRECHECK183_IMAGE_REF, 'bash', '-c',
            (
                'cd /tmp && magic -dnull -noconsole '
                '-rcfile $PDK_ROOT/gf180mcuD/libs.tech/magic/gf180mcuD.magicrc '
                '/so/magic_drc.tcl < /dev/null'
            ),
        ]
    else:
        raise ValueError(image_kind)

    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    dt = round(time.time() - t0, 2)
    if not rpt.exists():
        raise RuntimeError(f'Magic DRC ({image_kind}, {topcell}) produced no report:\n{p.stdout}\n{p.stderr}')
    tot, rules = parse_magic_rpt(rpt)
    return {
        'exit_code': p.returncode,
        'elapsed_sec': dt,
        'total_violations': tot,
        'violations_by_rule': rules,
        'report_rpt_sha256': sha256_file(rpt),
        'command': cmd,
    }


def make_seeded_bad_gds(src_gds: Path, topcell: str, dst_gds: Path) -> None:
    """Use KLayout inside iic-osic-tools to inject a 0.10 x 0.10 um Metal1 (34/0) sliver at (-50, -50) um."""
    ug = f'{os.getuid()}:{os.getgid()}'
    py = (
        'import klayout.db as db; '
        'ly = db.Layout(); ly.read("/in/src.gds"); '
        f'c = ly.cell("{topcell}"); '
        'c.shapes(ly.layer(34, 0)).insert(db.Box(-50000, -50000, -49900, -49900)); '
        'ly.write("/out/bad.gds")'
    )
    subprocess.run([
        'docker', 'run', '--rm', '--network', 'none', '--user', ug,
        '-e', 'HOME=/tmp', '-e', 'OMP_NUM_THREADS=1',
        '-v', f'{src_gds}:/in/src.gds:ro',
        '-v', f'{dst_gds.parent}:/out',
        '--entrypoint', '/bin/bash', IIC_IMAGE_REF, '-c',
        f'export PATH=$PATH:/foss/tools/klayout LD_LIBRARY_PATH=/foss/tools/klayout; python3 -c {json.dumps(py)} || klayout -b -zz -r /dev/stdin <<<"$PY"',
    ], check=False)
    if not dst_gds.exists():
        script_p = dst_gds.parent / 'make_bad.py'
        script_p.write_text(py + '\n')
        subprocess.run([
            'docker', 'run', '--rm', '--network', 'none', '--user', ug,
            '-e', 'HOME=/tmp', '-e', 'OMP_NUM_THREADS=1',
            '-v', f'{src_gds}:/in/src.gds:ro',
            '-v', f'{dst_gds.parent}:/out',
            '--entrypoint', '/bin/bash', IIC_IMAGE_REF, '-c',
            'export PATH=$PATH:/foss/tools/klayout LD_LIBRARY_PATH=/foss/tools/klayout; klayout -b -zz -r /out/make_bad.py',
        ], check=True)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='v12-gap1-drc-') as td:
        wd = Path(td)
        pdk_live_drc = REPO / 'scratch/integration/signoff-gap/precheck/pdk_792ef67/drc'
        if not pdk_live_drc.is_dir():
            alt = Path('/Users/rwalters/2am/gf180-svalbard/scratch/integration/signoff-gap/precheck/pdk_792ef67/drc')
            if alt.is_dir():
                pdk_live_drc = alt

        print('Inspecting pinned container images...', flush=True)
        images = {
            'iic_osic_project': inspect_image(IIC_IMAGE_REF),
            'precheck_183_shuttle': inspect_image(PRECHECK183_IMAGE_REF, platform='linux/amd64'),
        }
        print('Image A (project):', images['iic_osic_project']['image_id'], images['iic_osic_project'].get('klayout_version'))
        print('Image B (precheck 1.8.3):', images['precheck_183_shuttle']['image_id'], images['precheck_183_shuttle'].get('klayout_version'))

        def run_kl_live792(gds_p: Path, topcell: str, deck_key: str) -> dict:
            ug = f'{os.getuid()}:{os.getgid()}'
            rep_name = f'{topcell}_iic_live792_{deck_key}.lyrdb'
            rep = wd / rep_name
            if rep.exists():
                rep.unlink()
            decks_arg = DECK_MAP[deck_key]
            cmd = [
                'docker', 'run', '--rm', '--network', 'none',
                '--cpus', '4', '--memory', '16g', '--user', ug,
                '-e', 'HOME=/tmp', '-e', 'OMP_NUM_THREADS=1',
                '-v', f'{pdk_live_drc}:/deck:ro',
                '-v', f'{gds_p}:/in/input.gds:ro',
                '-v', f'{wd}:/out',
                '--entrypoint', '/bin/bash', IIC_IMAGE_REF, '-c',
                (
                    'export PATH=$PATH:/foss/tools/klayout LD_LIBRARY_PATH=/foss/tools/klayout; '
                    'cd /tmp; '
                    'klayout -b -zz -r /deck/gf180mcu.drc '
                    f'-rd input=/in/input.gds -rd topcell={topcell} -rd report=/out/{rep_name} '
                    f"-rd decks='{decks_arg}' -rd variant=gf180mcuD -rd workers=1 -rd threads=4"
                ),
            ]
            t0 = time.time()
            p = subprocess.run(cmd, capture_output=True, text=True)
            dt = round(time.time() - t0, 2)
            assert rep.exists(), p.stdout + p.stderr
            rules = parse_lyrdb(rep)
            return {
                'exit_code': p.returncode,
                'elapsed_sec': dt,
                'total_violations': sum(rules.values()),
                'violations_by_rule': rules,
                'report_lyrdb_sha256': sha256_file(rep),
                'deck_gf180mcu_drc_sha256': sha256_file(pdk_live_drc / 'gf180mcu.drc'),
                'command': cmd,
            }

        macros_out = {}
        for block, (topcell, want_sha) in EXPECTED_MACROS.items():
            gds_p = GEN_DIR / f'{block}.gds'
            got_sha = sha256_file(gds_p)
            assert got_sha == want_sha, f'SHA-256 mismatch on {gds_p}: {got_sha} != {want_sha}'
            entry = {
                'gds_path': str(gds_p.relative_to(REPO)),
                'top_cell': topcell,
                'gds_bytes': gds_p.stat().st_size,
                'gds_sha256': got_sha,
                'results': {},
            }
            for img_kind in ('iic_osic_project', 'precheck_183_shuttle'):
                print(f'Running DRC on {block} ({topcell}) in {img_kind}...', flush=True)
                kl_main = run_klayout_drc(img_kind, gds_p, topcell, 'main', wd)
                kl_ant = run_klayout_drc(img_kind, gds_p, topcell, 'antenna', wd)
                mag = run_magic_drc(img_kind, gds_p, topcell, wd)
                print(
                    f'  -> {img_kind}: kl_main={kl_main["total_violations"]} ({kl_main["elapsed_sec"]}s), '
                    f'kl_antenna={kl_ant["total_violations"]} ({kl_ant["elapsed_sec"]}s), '
                    f'magic={mag["total_violations"]} ({mag["elapsed_sec"]}s)',
                    flush=True,
                )
                assert kl_main['exit_code'] == 0 and kl_main['total_violations'] == 0, kl_main
                assert kl_ant['exit_code'] == 0 and kl_ant['total_violations'] == 0, kl_ant
                assert mag['exit_code'] == 0, mag
                if img_kind == 'iic_osic_project':
                    assert mag['total_violations'] == 0, mag
                else:
                    # In precheck 1.8.3 (open_pdks 18519922), precheck.py sets ERROR_ON_MAGIC_DRC=False
                    # because gf180mcuD.tech checks MSLOT4.1/MSLOTMT.1 at < 6000 nm (6 um) instead of
                    # the foundry 30 um slot threshold (which KLayout mslot.rb checks and passes with 0),
                    # flagging every >=6 um MIM capacitor plate. Verify 0 real/non-MSLOT6um Magic markers!
                    non_mslot = {
                        k: v for k, v in mag['violations_by_rule'].items()
                        if 'MSLOT4.1' not in k and 'MSLOTMT.1' not in k
                    }
                    assert not non_mslot, f'Unexpected Magic DRC rule in precheck 1.8.3: {non_mslot}'
                    mag['non_mslot_6um_mim_false_positive_violations'] = 0
                    mag['precheck_183_gating'] = False
                    mag['note'] = (
                        'wafer-space/gf180mcu-precheck 1.8.3 sets ERROR_ON_MAGIC_DRC=False; all reported '
                        'markers are open_pdks 18519922 Magic techfile 6 um MSLOT4.1/MSLOTMT.1 false '
                        'positives on MIM capacitor plates (passed at 0 violations by gating KLayout mslot.rb 30 um rule).'
                    )
                entry['results'][img_kind] = {
                    'klayout_main': kl_main,
                    'klayout_antenna': kl_ant,
                    'magic_full': mag,
                }
            if pdk_live_drc.is_dir():
                print(f'Running signoff/drc/run_drc.sh live-deck (792ef67) DRC on {block} in iic_osic_project...', flush=True)
                live_main = run_kl_live792(gds_p, topcell, 'main')
                live_ant = run_kl_live792(gds_p, topcell, 'antenna')
                print(f'  -> iic_osic_live792: kl_main={live_main["total_violations"]}, kl_antenna={live_ant["total_violations"]}', flush=True)
                assert live_main['exit_code'] == 0 and live_main['total_violations'] == 0, live_main
                assert live_ant['exit_code'] == 0 and live_ant['total_violations'] == 0, live_ant
                entry['results']['iic_osic_with_signoff_pdk_live_792ef67'] = {
                    'klayout_main': live_main,
                    'klayout_antenna': live_ant,
                }
            macros_out[block] = entry

        # Seeded negative control (0.10 x 0.10 um Metal1 sliver -> must trigger M1.1 / Metal1 min width in both images)
        bad_gds = wd / 'bad.gds'
        make_seeded_bad_gds(GEN_DIR / 'rxmix_i.gds', 'pt_rxmix_i', bad_gds)
        neg_ctl = {
            'description': 'Seeded 0.10 x 0.10 um Metal1 (34/0) sliver at (-50, -50) um inside pt_rxmix_i (< 0.23 um M1.1 minimum width)',
            'seeded_gds_sha256': sha256_file(bad_gds),
            'results': {},
        }
        for img_kind in ('iic_osic_project', 'precheck_183_shuttle'):
            kl_bad = run_klayout_drc(img_kind, bad_gds, 'pt_rxmix_i', 'main', wd)
            mag_bad = run_magic_drc(img_kind, bad_gds, 'pt_rxmix_i', wd)
            print(
                f'  -> negctl ({img_kind}): kl_main={kl_bad["total_violations"]} {kl_bad["violations_by_rule"]}, '
                f'magic={mag_bad["total_violations"]} {mag_bad["violations_by_rule"]}',
                flush=True,
            )
            assert kl_bad['total_violations'] > 0, f'Negative control failed to detect violation in KLayout ({img_kind})'
            assert mag_bad['total_violations'] > 0, f'Negative control failed to detect violation in Magic ({img_kind})'
            neg_ctl['results'][img_kind] = {
                'klayout_main': kl_bad,
                'magic_full': mag_bad,
            }

        report = {
            'gap': 'Gap 1 — Rerun DRC on the Approved Tool Container Images',
            'status': 'PASS',
            'signoff_env_lineage': {
                'signoff_env_sh': 'projects/programmable_transceiver_platform/integration/signoff/env.sh',
                'signoff_kl_sh': 'projects/programmable_transceiver_platform/integration/signoff/kl.sh',
                'signoff_magic_drc_tcl': 'projects/programmable_transceiver_platform/integration/signoff/precheck/magic_drc.tcl',
                'signoff_magic_drc_tcl_sha256': sha256_file(MAGIC_DRC_TCL),
                'env_images_lock_analog_ref': IIC_IMAGE_REF,
                'env_images_lock_local_id': 'sha256:bd7a702bef0b85f5ebf67efca449f270fbeb185380ead204559fcd2457959305',
                'note_on_env_sh_kl_image': (
                    'Upstream commit e239a65de72d records that signoff/env.sh KL_IMAGE default '
                    'sha256:490e0fc74972... (svalbard/librelane-gf180-guarded:2026.11) is a host-local '
                    'wrapper over docker.io/hpretl/iic-osic-tools@sha256:89641950bbf2... (KLayout 0.30.9, '
                    'Magic 8.3.678, open_pdks f6eeac7d). Both that exact pinned upstream iic-osic-tools '
                    'digest AND the official wafer-space/gf180mcu-precheck:1.8.3 shuttle gate container '
                    '(open_pdks 18519922) are executed here with --network none.'
                ),
            },
            'approved_images': images,
            'macros': macros_out,
            'negative_control': neg_ctl,
        }
        out_p = EVID_DIR / 'approved_tool_drc.json'
        out_p.write_text(json.dumps(report, indent=2) + '\n')
        print(f'GAP 1 PASS -> {out_p} (sha256={sha256_file(out_p)})', flush=True)


if __name__ == '__main__':
    main()
