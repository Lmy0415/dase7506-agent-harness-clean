"""Select distinct AppWorld families from public v1.1 metadata before inference."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.upstream' / 'InterventionBench'
PIN = '7fe53126b93e8d3ef7e28bafbf8db6c6060e679e'
STRATA = ('Add', 'Swap', 'Drop')


def archived_families():
    families = set()
    for path in (ROOT / 'results').rglob('branch_metrics.csv'):
        if 'upstream_baseline' in path.parts:
            continue
        with path.open() as handle:
            families.update(row['family_id'] for row in csv.DictReader(handle))
    return families


def select(stage, rounds, previous=()):
    data = SOURCE / 'data'
    file = data / 'appworld_interventions.jsonl'
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    conflicts = set(json.loads((data / 'known_limitations.json').read_text())['intervention_idx'])
    seen = archived_families() | {r['family_id'] for r in previous}
    eligible = [r for r in rows if not (r.get('skip') or r.get('_skipped'))
                and r['intervention_idx'] not in conflicts and r.get('modified_spec_b')
                and r.get('intervention_text') and r.get('evaluation_code')]
    salt = '7506-h-dev' if stage == 'pilot' else '7506-h-formal'
    def rank(row):
        key = f"{salt}|{row['base_task_id']}|{row['intervention_idx']}"
        return hashlib.sha256(key.encode()).digest()
    ordered = sorted(eligible, key=rank)
    selected = []
    for _ in range(rounds):
        for kind in STRATA:
            row = next(r for r in ordered if r['type'].endswith(kind)
                       and r['base_task_id'].split('_')[0] not in seen)
            family = row['base_task_id'].split('_')[0]
            seen.add(family)
            selected.append(dict(intervention_idx=row['intervention_idx'],
                                 base_task_id=row['base_task_id'], family_id=family, type=row['type']))
    return dict(cohort=stage, commit=PIN, sha256_data=hashlib.sha256(file.read_bytes()).hexdigest(),
                conditions=['A', 'B', 'A_to_B'], model='deepseek-flash', thinking='disabled',
                official_max_steps=40, official_max_output_tokens=2048, inject_fraction=0.5,
                historical_family_exclusions=len(archived_families()), known_text_conflicts=len(conflicts),
                rank_salt=salt, tasks=selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cohort', choices=('pilot', 'formal'))
    parser.add_argument('--rounds', type=int, default=1)
    args = parser.parse_args()
    if args.rounds < 1 or (args.cohort == 'pilot' and args.rounds != 1):
        parser.error('pilot uses one family per stratum; formal rounds must be positive')
    pilot = ROOT / 'protocol/upstream_pilot.json'
    previous = json.loads(pilot.read_text())['tasks'] if args.cohort == 'formal' else []
    print(json.dumps(select(args.cohort, args.rounds, previous), indent=2))


if __name__ == '__main__':
    main()
