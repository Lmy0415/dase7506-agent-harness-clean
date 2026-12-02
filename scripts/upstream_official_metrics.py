"""Run the released aggregate scorer on fresh H records in a temporary private directory."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.upstream_report import DEST, digest
from scripts.upstream_selection import ROOT, SOURCE


def write_lines(path, rows):
    with path.open('w') as handle:
        for row in rows:
            handle.write(json.dumps(row)+'\n')


def score(manifest):
    plan = json.loads(manifest.read_text())
    namespace = plan['cohort'] + '-' + digest(manifest)[:12]
    raw = ROOT / 'artifacts/raw/upstream' / namespace / 'live'
    with tempfile.TemporaryDirectory(dir=ROOT/'artifacts/raw') as tmp:
        base = Path(tmp)
        model_dir = base / 'results/appworld/deepseek-flash'
        model_dir.mkdir(parents=True)
        add = []
        for condition in plan['conditions']:
            trajectories = []
            for task in plan['tasks']:
                path = raw / str(task['intervention_idx']) / condition / 'result.json'
                run = json.loads(path.read_text())
                if not run.get('trajectory'):
                    raise ValueError(f'Missing native trajectory for {task["intervention_idx"]} {condition}')
                trajectories.append(run['trajectory'])
                if run.get('add_assertions'):
                    add.append(run['add_assertions'])
            filename = condition.replace('A_to_B','AtoB') + '_trajectories.jsonl'
            write_lines(model_dir / filename, trajectories)
        write_lines(base/'add.jsonl', add)
        subprocess.run([sys.executable, str(SOURCE/'scripts/eval.py'), '--results', str(base/'results'),
                        '--data', str(SOURCE/'data'),'--output',str(base/'scores.json'),
                        '--appworld-add-assertions',str(base/'add.jsonl')],check=True)
        metrics, = json.loads((base/'scores.json').read_text())
        (DEST / f'official_metrics_{plan["cohort"]}.json').write_text(json.dumps(metrics,indent=2)+'\n')


if __name__ == '__main__':
    for arg in sys.argv[1:]:
        score(Path(arg))
