"""Reproduce descriptive counts and a controlled test of the injection turn offline."""
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from scripts.upstream_selection import ROOT, SOURCE


def receipt_control(inject):
    from interventionbench.runner.workers.appworld import _react_loop
    marker = 'simulated-receipt-123'
    # Only the model adapter is replaced. The pinned upstream constructs the turns.
    calls = []
    class Recorder:
        def chat(self, messages, **kwargs):
            calls.append([m.content for m in messages])
            return SimpleNamespace(content='finished', usage={})
    world = SimpleNamespace(task_completed=lambda: True,
                            evaluate=lambda **kwargs: SimpleNamespace(success=False, pass_percentage=0))
    _react_loop(world, [{'role': 'user', 'content': 'Original goal'}], [], Recorder(), 1,
                inject_after=0 if inject else None, inject_text='Add a task' if inject else None, initial_obs=marker)
    assert len(calls) == 1
    return {'previous_receipt_visible': any(marker in m for m in calls[0]),
            'intervention_visible': any('Add a task' in m for m in calls[0])}


def main():
    sys.path.insert(0, str(SOURCE / 'src'))
    for name in ('USE_ACK','USE_IV_RESTATE_A','USE_SYSPROMPT_MITIGATION','USE_TYPEHINT'):
        os.environ[name] = '0'
    rows = [json.loads(s) for s in (SOURCE / 'data/appworld_interventions.jsonl').read_text().splitlines()]
    active = [r for r in rows if not (r.get('skip') or r.get('_skipped'))]
    models = [r for r in json.loads((SOURCE / 'results/_results/adaptability.json').read_text())
              if r['domain'] == 'appworld']
    directory = ROOT / 'results/upstream_baseline'
    directory.mkdir(exist_ok=True)
    summary = {}
    for tag in ['Add', 'Swap', 'Drop', 'Cancel']:
        by_model = [m['by_type'][tag] for m in models]
        counts = {key: sum(m[key] for m in by_model) for key in ('n', 'both', 'b_pass')}
        counts['active_v11_cells'] = sum(r['type'].endswith(tag) for r in active)
        counts['released_cells_per_model'] = sorted({m['n'] for m in by_model})
        summary[tag] = counts
    controls = {'ordinary':receipt_control(False),'at_injection':receipt_control(True)}
    assert controls['ordinary'] == {'previous_receipt_visible':True,'intervention_visible':False}
    assert controls['at_injection'] == {'previous_receipt_visible':False,'intervention_visible':True}
    hist = {}
    with (ROOT / 'results/harness_v5/branch_metrics.csv').open() as handle:
        for r in csv.DictReader(handle):
            if r['arm'] != 'A':
                continue
            entry = hist.setdefault(r['cohort'], Counter())
            entry.update({'n':1,'archived_official':int(r['official']),'strict':int(r['strict'])})
    output = {'scope':'Published model-by-instance summary, archive, and scripted control',
              'raw_v11_rows':len(rows),'active':len(active),'skipped':len(rows)-len(active),
              'appworld_model_rows':len(models),'published_summary':summary,
              'archive_custom_A':hist,'native_loop_control':controls}
    (directory / 'release_audit.json').write_text(json.dumps(output,indent=2)+'\n')


if __name__ == '__main__':
    main()
