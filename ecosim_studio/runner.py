"""Run one ABMEcoSim simulation into an execution folder (subprocess entry point).

    python -m ecosim_studio.runner --project DIR --exec-dir DIR \
        --model models/model.json --scenarios scenarios/scenarios.json --seed 42

--model and --scenarios are paths relative to the project (or absolute), in
any folder: ABMEcoSim's ``models``/``scenarios`` paths are pointed to the
folder of each chosen file. A bare name (model.json) means the file in the
project's models/ (scenarios/) folder, as before.

Follows execute_model.py and the notebook Kaldor_Schumpeter_corrigido.ipynb:
a config_resolved.json points ABMEcoSim's runs/results folders to the
execution folder (the project folder is only read), the seed is fixed, and
the observers' parquet files are listed in metadata.json. Progress and
errors are written to status.json; stdout/stderr go to log.txt (handled by
the server). Each run is a fresh process, so the project's ``agents`` and
``spaces`` packages are always imported anew.
"""
import argparse
import datetime as dt
import json
import sys
import time
import traceback
from pathlib import Path


def write_status(exec_dir, **status):
    path = exec_dir / 'status.json'
    current = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    current.update(status)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(current, indent=2, default=str), encoding='utf-8')
    tmp.replace(path)


def definition_path(project, filename, default_dir):
    """Absolute path of a model/scenarios file given relative to the project."""
    path = Path(filename)
    if not path.is_absolute():
        if len(path.parts) == 1 and not (project / path).is_file():
            path = Path(default_dir) / path
        path = project / path
    return path.resolve()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--exec-dir', required=True)
    parser.add_argument('--model', default='models/model.json')
    parser.add_argument('--scenarios', default='scenarios/scenarios.json')
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args(argv)

    project = Path(args.project).resolve()
    exec_dir = Path(args.exec_dir).resolve()
    model_path = definition_path(project, args.model, 'models')
    scenarios_path = definition_path(project, args.scenarios, 'scenarios')
    sys.dont_write_bytecode = True
    started = time.time()
    write_status(exec_dir, state='running', started=dt.datetime.now().isoformat(),
                 model_file=args.model, scenarios_file=args.scenarios, seed=args.seed)
    try:
        from .migrate import block_old_framework
        block_old_framework()
        import ABMEcoSim

        config_file = project / 'config.json'
        config = (json.loads(config_file.read_text(encoding='utf-8'))
                  if config_file.is_file() else {})
        paths = {'app': project, 'models': model_path.parent,
                 'scenarios': scenarios_path.parent}
        for name in ('runs', 'results', 'analisys'):
            paths[name] = exec_dir / name
            paths[name].mkdir(exist_ok=True)
        config['paths'] = {name: str(path) + '/' for name, path in paths.items()}
        (exec_dir / 'config_resolved.json').write_text(json.dumps(config, indent=2),
                                                        encoding='utf-8')

        # as an argument the seed has precedence over the one in model.json;
        # the framework seeds random, numpy and sim.random, for each run
        sim = ABMEcoSim.Simulation(str(exec_dir) + '/', 'config_resolved.json',
                                   model_file=model_path.name,
                                   scenarios_file=scenarios_path.name,
                                   clean_run=False, seed=args.seed)
        sim.shock_seed = args.seed

        scenarios = sim.json_scenarios_defs.get('scenarios', {})
        total_runs = sum(int(s.get('scenario_parameters', {}).get('no_of_runs', 1))
                         for s in scenarios.values())
        write_status(exec_dir, total_runs=total_runs,
                     total_steps=max((int(s.get('scenario_parameters', {})
                                      .get('no_of_steps', 0))
                                      for s in scenarios.values()), default=0))
        sim.execute_simulation()

        observers = [{
            'name': name,
            'kind': observer.entity_kind,
            'entity': observer.observable_entity,
            'id_column': observer.entity_name_key,
            'vars': list(observer.agent_vars),
            'file': str(Path(observer.filename).resolve()),
        } for name, observer in sim.observers.items()]
        metadata = {
            'seed': args.seed, 'python': sys.version, 'ABMEcoSim': ABMEcoSim.__file__,
            'project': str(project), 'model_file': args.model,
            'scenarios_file': args.scenarios, 'model': sim.json_model_defs,
            'scenarios': sim.json_scenarios_defs, 'observers': observers,
            'agents': {t: len(sim.agents_of_type(t)) for t in
                       sorted({a.type for a in sim.agents.values()})}
            if getattr(sim, 'agents', None) else {},
        }
        (exec_dir / 'metadata.json').write_text(
            json.dumps(metadata, indent=2, default=str, ensure_ascii=False), encoding='utf-8')
        write_status(exec_dir, state='done', finished=dt.datetime.now().isoformat(),
                     duration=round(time.time() - started, 3))
        return 0
    except Exception as error:
        traceback.print_exc()
        write_status(exec_dir, state='error', finished=dt.datetime.now().isoformat(),
                     duration=round(time.time() - started, 3),
                     error=f'{type(error).__name__}: {error}',
                     traceback=traceback.format_exc())
        return 1


if __name__ == '__main__':
    sys.exit(main())
