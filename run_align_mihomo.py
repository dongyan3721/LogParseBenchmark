"""Align all local logs against a pinned Mihomo version without external services."""
import argparse
from pathlib import Path

from src.generator.mihomo_alignment import run


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repo', type=Path, required=True)
    ap.add_argument('--logs', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--version', default='1.19.13')
    ap.add_argument('--limit', type=int)
    args = ap.parse_args()
    if any('loghub' in str(p).lower() for p in (args.repo, args.logs, args.output)):
        raise ValueError('target benchmark paths are forbidden')
    result = run(args.repo, args.logs, args.output, args.version, args.limit)
    print({k: v for k, v in result.items() if k in ('totals', 'unique_rows', 'matched_templates')})
