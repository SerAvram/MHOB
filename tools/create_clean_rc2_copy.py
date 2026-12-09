#!/usr/bin/env python3
"""Make an isolated RC2 reproduction tree, without any frozen/run outputs.

The original RC2 experiment and its evidence are NEVER modified. Only stdlib.
"""
from __future__ import annotations
import argparse
import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
SELECTED_DIRS = ('src','tools','tests','scripts','docs','examples','calibration')
SELECTED_FILES = ('pyproject.toml','requirements-dev.txt','RC2_SOURCE_INTEGRITY.json')

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    dst = args.destination.expanduser().resolve()
    if dst == SOURCE or SOURCE in dst.parents or dst in SOURCE.parents:
        raise SystemExit('Destination must be separate from the original project and outside it')
    if dst.exists():
        raise SystemExit(f'Destination already exists; refusing to overwrite: {dst}')
    dst.mkdir(parents=True)
    ignoring = shutil.ignore_patterns('__pycache__','*.pyc','*.pyo','.pytest_cache','.venv','*.egg-info')
    try:
        for name in SELECTED_DIRS:
            shutil.copytree(SOURCE / name, dst / name, ignore=ignoring)
        for name in SELECTED_FILES:
            shutil.copy2(SOURCE / name, dst / name)
        (dst / 'experiments' / 'configs').mkdir(parents=True)
        for f in (SOURCE / 'experiments' / 'configs').glob('*.json'):
            if f.name != 'rc2_main_FROZEN.json':
                shutil.copy2(f, dst / 'experiments' / 'configs' / f.name)
        # A clean tree must not contain frozen main data; freeze requires pilot acceptance.
        assert not (dst / 'experiments' / 'configs' / 'rc2_main_FROZEN.json').exists()
        print('Clean reproduction tree:', dst)
        print('No .venv, no pre-existing results, no frozen main configuration.')
        print('Next: cd', dst, '&& python3.12 -m venv .venv')
    except BaseException:
        shutil.rmtree(dst)
        raise

if __name__ == '__main__':
    main()
