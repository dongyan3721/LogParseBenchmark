"""Build an auditable source-only transfer pilot; never read target benchmarks."""
import argparse
import json
from pathlib import Path

from src.extractor.transfer_extractor import DONORS, mine_repositories
from src.generator.transfer_corpus import audit_service, get_llm_plans, generate


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repos', type=Path, default=Path('repos'))
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--stage', choices=('extract', 'audit', 'generate'), required=True)
    ap.add_argument('--service-logs', type=Path)
    ap.add_argument('--llm', action='store_true')
    ap.add_argument('--llm-limit', type=int, default=240)
    ap.add_argument('--model', default='deepseek-flash')
    ap.add_argument('--samples', type=int, default=16)
    ap.add_argument('--existing-train', type=Path)
    ap.add_argument('--existing-test', type=Path)
    args = ap.parse_args()
    if any('loghub' in str(p).lower() for p in (args.repos, args.output, args.service_logs,
                                              args.existing_train, args.existing_test) if p):
        raise ValueError('target benchmark paths are forbidden')
    args.output.mkdir(parents=True, exist_ok=True)
    if args.stage == 'extract':
        entries, manifest = mine_repositories(args.repos)
        with (args.output/'source_catalog.jsonl').open('w', encoding='utf-8') as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False)+'\n')
        (args.output/'source_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        print(json.dumps(manifest, indent=2))
        return
    with (args.output/'source_catalog.jsonl').open(encoding='utf-8') as fh:
        entries = [json.loads(line) for line in fh]
    if any(entry['repo'] not in DONORS for entry in entries):
        raise ValueError('catalog contains a non-allowlisted source')
    if args.stage == 'audit':
        if args.service_logs is None:
            ap.error('--service-logs is required for audit')
        result = audit_service(args.service_logs, entries, args.output)
        print(json.dumps({k: v for k, v in result.items() if k not in ('counts', 'files')}, indent=2))
    else:
        plan_path = args.output/'llm_value_plans.json'
        plans = (get_llm_plans(entries, args.output, args.model, limit=args.llm_limit) if args.llm
                 else json.loads(plan_path.read_text(encoding='utf-8')) if plan_path.exists() else {})
        result = generate(entries, args.output, plans, args.existing_train, args.existing_test, samples=args.samples)
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
