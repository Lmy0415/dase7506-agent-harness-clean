"""Export only allowlisted scores, counts and file digests from local live runs."""
import csv
import hashlib
import json
from pathlib import Path

from scripts.upstream_batch import ARMS
from scripts.upstream_selection import ROOT
from scripts.upstream_usage import measure_cell
from src.upstream_budget import cell_usage, preflight
from src.upstream_paired import summarize_paired

DEST = ROOT / 'results/upstream_baseline'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(name, rows):
    with (DEST / name).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_json(name, obj):
    (DEST / name).write_text(json.dumps(obj, indent=2, allow_nan=False)+'\n')


def extract(path, arm, condition):
    raw = json.loads(path.read_text()) if path.is_file() else {}
    traj = raw.get('trajectory') or {}
    md = traj.get('metadata', {})
    source_score = md.get('a_score' if condition == 'A' else 'b_score')
    if condition == 'A_to_B':
        passed = raw.get('type_aware_pass')
    else:
        passed = source_score >= 0.999 if source_score is not None else None
    replay = raw.get('replay') or {}
    sides = raw.get('add_assertions') or {}
    counts = md.get('simulator_counts', {})
    rcounts = md.get('replay_simulator_counts', {})
    usage = measure_cell(path) if path.is_file() and arm == 'H' else {}
    dispatches = usage.get('simulator_dispatches_new') if arm == 'H' else counts.get('simulator_dispatches', 0) if counts else None
    total_dispatches = usage.get('simulator_dispatches') if arm == 'H' else (dispatches + rcounts.get('simulator_dispatches', 0) if dispatches is not None else None)
    return {
        'status':raw.get('status','missing'), 'pass':passed, 'score_original':md.get('a_score'),
        'score_revised':md.get('b_score'),'injection_step':md.get('inject_step'),
        'replay_actions':replay.get('actual_replay_actions'),'exact_action_prefix':replay.get('exact_action_prefix'),
        'observations_compared':replay.get('returned_replay_observations'),
        'observation_mismatches':replay.get('mismatched_replay_observations'),
        'original_substantive_pass':sides.get('original',{}).get('substantive_pass'),
        'added_substantive_pass':sides.get('added',{}).get('substantive_pass'),
        'simulator_dispatches_total':total_dispatches,'simulator_dispatches_new':dispatches,
        'new_function_calls':counts.get('function_calls'),'new_auto_login_dispatches':counts.get('automatic_login_dispatches'),
        'python_blocks_total':usage.get('executed_repl_blocks'),
        'stop_reason':md.get('stop_reason'), 'result_sha256':digest(path) if path.is_file() else None,
        'source_A_sha256':raw.get('source_A_sha256')}


def main():
    ledger = cell_usage()
    rows, traces, families = [], [], {}
    for stage in ('pilot','formal'):
        manifest = ROOT / f'protocol/upstream_{stage}.json'
        if not manifest.is_file():
            continue
        plan = json.loads(manifest.read_text())
        families[stage] = [t['intervention_idx'] for t in plan['tasks']]
        namespace = stage + '-' + digest(manifest)[:12]
        for task in plan['tasks']:
            idx = task['intervention_idx']
            for arm, (_, folder) in ARMS.items():
                for condition in plan['conditions']:
                    path = ROOT / 'artifacts/raw' / folder / namespace / 'live' / str(idx) / condition / 'result.json'
                    identifier = f'{namespace}/{arm}/{idx}/{condition}'
                    meter = ledger.get(identifier, {})
                    keys = ('attempts','settled','open','input_tokens','output_tokens','cache_hit_tokens','settled_nano_usd','held_nano_usd')
                    row = dict(cohort=stage, **task, arm=arm, condition=condition, **extract(path, arm, condition),
                               **{k:meter.get(k,0) for k in keys}, observed_models='|'.join(meter.get('models',[])),
                               provider_fingerprints='|'.join(meter.get('fingerprints',[])))
                    rows.append(row)
                    traces.append(dict(cell=identifier, local_result=str(path.relative_to(ROOT)), sha256=row['result_sha256'],
                                       replay_source_sha256=row['source_A_sha256'], status=row['status']))
    DEST.mkdir(exist_ok=True)
    write_csv('cells.csv',rows)
    write_csv('trace_manifest.csv',traces)
    write_json('paired.json',summarize_paired(rows,families))
    budget = preflight()
    budget.pop('deepseek_credential_present',None)
    budget['study_cost_nano_usd'] = sum(v['settled_nano_usd'] for v in ledger.values())
    budget['study_open_reservations_nano_usd'] = sum(v['held_nano_usd'] for v in ledger.values())
    write_json('budget.json',budget)


if __name__ == '__main__':
    main()
