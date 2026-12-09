#!/usr/bin/env python3
"""Read JSON from `inspect-scenarios`; summarize without changing any inputs."""
import json
import sys
from collections import Counter
from pathlib import Path


def main():
    if len(sys.argv)!=2:
        raise SystemExit('Usage: python tools/summarize_scenario_diagnostics_v061.py path/to/inspect.json')
    rows=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    if not isinstance(rows,list):
        raise SystemExit('Expected JSON list produced by inspect-scenarios')
    n=len(rows)
    print(f'snapshots={n}; valid={sum(r.get("preparation_status")=="VALID" for r in rows)}; '
          f'mismatch={sum(r.get("target_mismatch") is True for r in rows)}')
    print('family | snapshots | VALID | mismatch | observed(low/medium/high)')
    for family in sorted(set(r['topology'] for r in rows)):
        group=[r for r in rows if r['topology']==family]
        counts=Counter(r.get('observed_contention') for r in group)
        print(f'{family} | {len(group)} | '
              f'{sum(r.get("preparation_status")=="VALID" for r in group)} | '
              f'{sum(r.get("target_mismatch") is True for r in group)} | '
              f'{counts["low"]}/{counts["medium"]}/{counts["high"]}')


if __name__=='__main__':
    main()
