"""Resume a frozen live cohort, at most two simulator processes at a time."""
import argparse
import concurrent.futures
import json
import subprocess
import threading
from pathlib import Path

from scripts.upstream_cell import ROOT, sha
from src.upstream_budget import cell_usage

ARMS = {'H': ('upstream_cell', 'upstream'), 'custom': ('upstream_custom', 'upstream_custom')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--arms', choices=ARMS, nargs='+', default=list(ARMS))
    parser.add_argument('--workers', type=int, choices=(1, 2), default=2)
    parser.add_argument('--live', action='store_true', required=True)
    args = parser.parse_args()
    manifest = args.manifest.resolve()
    data = json.loads(manifest.read_text())
    namespace = data['cohort'] + '-' + sha(manifest.read_bytes())[:12]
    stop = threading.Event()

    def run_family(idx, arm):
        module, dirname = ARMS[arm]
        for condition in data['conditions']:
            if stop.is_set():
                return
            cmd = [str(ROOT / '.venv/bin/python'), '-m', 'scripts.'+module,
                   '--manifest', str(manifest), '--idx', str(idx), '--condition', condition, '--live']
            try:
                subprocess.run(cmd, cwd=ROOT, check=True)
                record = ROOT / 'artifacts/raw' / dirname / namespace / 'live' / str(idx) / condition / 'result.json'
                result = json.loads(record.read_text())
                usage = cell_usage().get(f'{namespace}/{arm}/{idx}/{condition}', {})
                if usage.get('open', 0) or result['status'] == 'execution_or_evaluation_error':
                    raise RuntimeError(f'{arm} {idx} {condition} needs review before new dispatches')
            except Exception:
                stop.set()
                raise

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        jobs = []
        for position, task in enumerate(data['tasks']):
            arms = args.arms if position % 2 == 0 else list(reversed(args.arms))
            for arm in arms:
                jobs.append(executor.submit(run_family, task['intervention_idx'], arm))
        for job in concurrent.futures.as_completed(jobs):
            job.result()


if __name__ == '__main__':
    main()
