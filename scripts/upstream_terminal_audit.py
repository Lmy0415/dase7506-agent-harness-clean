"""Reopen a saved H terminal state to identify individual revised assertion failures locally."""
import argparse
import json
import os
from types import SimpleNamespace
from pathlib import Path

from scripts.upstream_cell import DATA, ROOT, install_upstream
from scripts.upstream_usage import simulator_logs


def inspect(path):
    raw = json.loads(path.read_text())
    traj = raw['trajectory']
    md = traj['metadata']
    idx, task = traj['intervention_idx'], traj['task_ref']
    source = simulator_logs(path.parent, task, idx, traj['condition']).parent / 'dbs'
    os.environ['APPWORLD_ROOT'] = str(ROOT / '.appworld')
    from appworld.apps.lib.models.db import get_db_home_path
    from appworld.collections.models import ModelCollection
    from appworld.task import Task
    from appworld.apps.lib.apis.local_remote import set_local_date_and_time, unset_local_date_and_time
    _, assertions, _ = install_upstream()
    row = json.loads(DATA.read_text().splitlines()[idx])
    original = Task.load(task)
    target = get_db_home_path(storage_type='memory', type='task_output', task_id=task)
    models = ModelCollection.load(to_db_home_path=target, from_db_home_path=str(source.resolve()),
                                  load_apps=original.allowed_apps)
    freezer = set_local_date_and_time(original.datetime)
    try:
        tracker, code = assertions.run_inline_evaluator(SimpleNamespace(task=original,models=models),
                                                        row['evaluation_code'])
        blocks = assertions.tracker_assertions(tracker, code)
    finally:
        unset_local_date_and_time(freezer)
        models.close()
    passed = sum(r['status']=='pass' for r in blocks)
    if (passed,len(blocks)) != (md['b_eval_inline_n_pass'],md['b_eval_inline_n_total']):
        raise ValueError('Saved-state rerating did not reproduce the original assertion counts.')
    return {'intervention_idx':idx,'pass':passed,'total':len(blocks),'assertions':blocks}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result',type=Path)
    args = parser.parse_args()
    target = args.result.parent / 'private_revised_assertions.json'
    if not target.is_file():
        target.write_text(json.dumps(inspect(args.result),indent=2)+'\n')
    result = json.loads(target.read_text())
    print(result['intervention_idx'],result['pass'],result['total'])
