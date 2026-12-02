"""Verify the frozen manifests, 90 private results, public roll-up and shared ledger."""
import csv
import json
from pathlib import Path

from scripts.upstream_report import DEST, digest
from scripts.upstream_selection import ROOT, archived_families


def main():
    rows = list(csv.DictReader((DEST / 'cells.csv').open()))
    traces = list(csv.DictReader((DEST / 'trace_manifest.csv').open()))
    seen = archived_families()
    for cohort, expected in [('pilot',3),('formal',12)]:
        manifest = json.loads((ROOT / f'protocol/upstream_{cohort}.json').read_text())
        families = {r['family_id'] for r in manifest['tasks']}
        assert len(families) == expected and not families & seen
        seen.update(families)
        these = [r for r in rows if r['cohort']==cohort]
        keys = {(r['intervention_idx'],r['arm'],r['condition']) for r in these}
        expected_keys = {(str(t['intervention_idx']),arm,c) for t in manifest['tasks']
                         for arm in ('H','custom') for c in manifest['conditions']}
        assert keys == expected_keys and len(keys) == len(these)
        h = [r for r in these if r['arm']=='H']
        native = json.loads((DEST / f'official_metrics_{cohort}.json').read_text())
        for c,k in [('A','SR_A'),('B','SR_B'),('A_to_B','SR_AB')]:
            group = [r for r in h if r['condition']==c]
            assert all(r['pass'] in ('True','False') for r in group)
            assert abs(native[k]-sum(r['pass']=='True' for r in group)/expected) < 1e-12
    assert len(traces) == len(rows) == 90
    checked = set()
    for trace in traces:
        path = ROOT / trace['local_result']
        assert path.is_file() and digest(path)==trace['sha256'] and path not in checked
        checked.add(path)
        if path.parent.name == 'A_to_B':
            assert trace['replay_source_sha256']==digest(path.parents[1]/'A/result.json')
    budget = json.loads((DEST/'budget.json').read_text())
    assert sum(int(r['settled_nano_usd']) for r in rows)==budget['study_cost_nano_usd']
    assert sum(int(r['held_nano_usd']) for r in rows)==budget['study_open_reservations_nano_usd']
    assert budget['settled_nano_usd']+budget['held_nano_usd']+budget['available_nano_usd']==10_000_000_000
    assert all(r['observed_models']=='deepseek-flash' for r in rows)
    print(f'Verified {len(checked)} raw files, 30 replay source hashes, native marginal scores and shared budget.')


if __name__ == '__main__':
    main()
