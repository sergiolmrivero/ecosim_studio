"""Run the SimpleEconomy project with ecosim_studio.runner, outside the Studio server.

    python run_simple_economy.py                  # seed 42, default model/scenarios
    python run_simple_economy.py --seed 7 --label test

Like the Studio, it creates workspace/executions/SimpleEconomy/<timestamp>/
and runs ``python -m ecosim_studio.runner`` there in a fresh process. Output is shown
on the terminal and saved to log.txt, so the run also appears in the Studio's
results view.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT = APP_DIR / 'workspace' / 'projects' / 'SimpleEconomy'
EXECUTIONS = APP_DIR / 'workspace' / 'executions' / 'SimpleEconomy'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--model', default='models/model.json')
    parser.add_argument('--scenarios', default='scenarios/scenarios.json')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--label', default='')
    args = parser.parse_args(argv)

    exec_id = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    exec_dir = EXECUTIONS / exec_id
    exec_dir.mkdir(parents=True)
    (exec_dir / 'status.json').write_text(json.dumps({
        'state': 'starting', 'label': args.label, 'project': PROJECT.name,
        'model_file': args.model, 'scenarios_file': args.scenarios,
        'seed': args.seed, 'created': dt.datetime.now().isoformat()}, indent=2),
        encoding='utf-8')

    print(f'Execution folder: {exec_dir}')
    env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONDONTWRITEBYTECODE='1')
    cmd = [sys.executable, '-m', 'ecosim_studio.runner', '--project', str(PROJECT),
           '--exec-dir', str(exec_dir), '--model', args.model,
           '--scenarios', args.scenarios, '--seed', str(args.seed)]
    with open(exec_dir / 'log.txt', 'w', encoding='utf-8') as log:
        process = subprocess.Popen(cmd, cwd=str(APP_DIR), env=env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in process.stdout:
            sys.stdout.write(line)
            log.write(line)
        code = process.wait()

    status = json.loads((exec_dir / 'status.json').read_text(encoding='utf-8'))
    print(f"\nState: {status.get('state')}  duration: {status.get('duration')} s")
    if status.get('state') == 'error':
        print(f"Error: {status.get('error')}")
    else:
        metadata = json.loads((exec_dir / 'metadata.json').read_text(encoding='utf-8'))
        for obs in metadata['observers']:
            print(f"  {obs['name']}: {obs['file']}")
    return code


if __name__ == '__main__':
    sys.exit(main())
