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
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from .project import set_length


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


def limit_memory(gigabytes):
    if gigabytes:
        try:
            import resource
            limit = int(gigabytes * 1024 ** 3)
            resource.setrlimit(resource.RLIMIT_DATA, (limit, limit))
        except (ImportError, ValueError, OSError):
            print('The memory limit is not available on this computer', file=sys.stderr)


def set_limits(exec_dir, seconds, gigabytes):
    """Stop this process when it runs too long or needs too much memory.

    The timer also works while the model is in an endless loop, and without
    the server that started the run. The memory limit needs Linux or macOS.
    """
    if seconds:
        def stop():
            write_status(exec_dir, state='limit_reached', finished=dt.datetime.now().isoformat(),
                         duration=seconds, error=f'The run was stopped after its time limit of '
                                                 f'{seconds:g} seconds')
            os._exit(3)
        timer = threading.Timer(seconds, stop)
        timer.daemon = True
        timer.start()
    limit_memory(gigabytes)


def selected_scenarios(exec_dir, scenarios_path, args):
    """A copy of the scenarios file with one scenario, or other runs and periods."""
    data = json.loads(scenarios_path.read_text(encoding='utf-8'))
    if args.scenario:
        data['scenarios'] = {args.scenario: data['scenarios'][args.scenario]}
    for scenario in data['scenarios'].values():
        set_length(scenario, args.runs, args.periods)
    path = exec_dir / 'scenarios_resolved.json'
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--exec-dir', required=True)
    parser.add_argument('--model', default='models/model.json')
    parser.add_argument('--scenarios', default='scenarios/scenarios.json')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--scenario', help='run only this scenario')
    parser.add_argument('--runs', type=int, help='number of runs instead of the one in the file')
    parser.add_argument('--periods', type=int, help='number of periods instead of the one in the file')
    parser.add_argument('--only-run', type=int, help='run only the run with this number')
    parser.add_argument('--parallel', type=int, help='processes for the runs')
    parser.add_argument('--time-limit', type=float, help='seconds before the run is stopped')
    parser.add_argument('--memory-limit', type=float, help='gigabytes before the run is stopped')
    args = parser.parse_args(argv)

    project = Path(args.project).resolve()
    exec_dir = Path(args.exec_dir).resolve()
    model_path = definition_path(project, args.model, 'models')
    scenarios_path = definition_path(project, args.scenarios, 'scenarios')
    sys.dont_write_bytecode = True
    started = time.time()
    set_limits(exec_dir, args.time_limit, args.memory_limit)
    write_status(exec_dir, state='running', pid=os.getpid(), started=dt.datetime.now().isoformat(),
                 model_file=args.model, scenarios_file=args.scenarios, seed=args.seed)
    try:
        from .migrate import block_old_framework
        block_old_framework()
        import ABMEcoSim
        if not hasattr(ABMEcoSim, 'PhaseSchedule') and 'PhaseSchedule' in \
                model_path.read_text(encoding='utf-8'):
            raise RuntimeError('This model needs a newer version of ABMEcoSim (0.4.0 or later)')

        config_file = project / 'config.json'
        config = (json.loads(config_file.read_text(encoding='utf-8'))
                  if config_file.is_file() else {})
        paths = {'app': project, 'models': model_path.parent,
                 'scenarios': scenarios_path.parent}
        for name in ('runs', 'results', 'analisys'):
            paths[name] = exec_dir / name
            paths[name].mkdir(exist_ok=True)
        if args.scenario or args.runs or args.periods:
            scenarios_path = selected_scenarios(exec_dir, scenarios_path, args)
            paths['scenarios'] = scenarios_path.parent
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
        parallel = args.parallel or (sim.json_model_defs.get('simulation_parameters') or {}
                                     ).get('parallel_runs', 1)
        if args.only_run is not None:
            total_runs, parallel = len(scenarios), 1
        write_status(exec_dir, total_runs=total_runs, parallel=parallel,
                     total_steps=max((int(s.get('scenario_parameters', {})
                                      .get('no_of_steps', 0))
                                      for s in scenarios.values()), default=0))
        if args.only_run is None:
            sim.execute_simulation(parallel_runs=args.parallel)
        else:
            sim.initialize_simulation()
            sim.pre_simulation()
            for scenario in sim.scenarios.values():
                sim.active_scenario = scenario
                scenario.pre_scenario()
                scenario.execute_run(args.only_run)
                scenario.post_scenario()
            sim.post_simulation()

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
    except MemoryError:
        write_status(exec_dir, state='limit_reached', finished=dt.datetime.now().isoformat(),
                     duration=round(time.time() - started, 3),
                     error=f'The run was stopped: it needed more than {args.memory_limit:g} GB of memory')
        return 1
    except Exception as error:
        traceback.print_exc()
        write_status(exec_dir, state='error', finished=dt.datetime.now().isoformat(),
                     duration=round(time.time() - started, 3),
                     error=f'{type(error).__name__}: {error}',
                     traceback=traceback.format_exc())
        return 1


if __name__ == '__main__':
    sys.exit(main())
