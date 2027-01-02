"""The commands for specification projects (see cli.py)."""
import argparse
import json
import sys
from pathlib import Path

from .project import SPEC, ProjectError, read_json

NAMES = ('check', 'run', 'calibrate', 'stage', 'status', 'decide', 'confirm', 'approve', 'allow',
         'conflicts', 'resolve', 'from-code', 'claude-setup', 'mcp', 'hook')


def show(findings, technical=False):
    for f in findings:
        place = f' [{", ".join(f["items"])}]' if f['items'] else ''
        print(f'  {f["code"]} {f["severity"]}: {f["message"]}{place}')
        if technical and f.get('technical'):
            print(f'      {f["technical"]}')


def _parser():
    parser = argparse.ArgumentParser(prog='ecosimstudio')
    commands = parser.add_subparsers(dest='command', required=True)

    def add(name, text):
        p = commands.add_parser(name, help=text, description=text)
        if name != 'hook':
            p.add_argument('project', help='folder or name of the project')
        return p
    p = commands.add_parser('check', help='run checks; exit code 1 if something is blocking')
    p.add_argument('what', choices=['spec', 'config', 'code', 'tests', 'accounting', 'facts', 'document'])
    p.add_argument('project')
    p.add_argument('--execution', help='for accounting and facts; default: the last one')
    p.add_argument('--json', action='store_true')
    p.add_argument('--technical', action='store_true')
    p = add('run', 'run a scenario and wait')
    p.add_argument('--scenario')
    p.add_argument('--seed', type=int)
    p.add_argument('--runs', type=int)
    p.add_argument('--periods', type=int)
    p = add('calibrate', 'run an approved calibration request')
    p.add_argument('request')
    p = add('stage', 'do one stage of the workflow')
    p.add_argument('stage')
    who = p.add_mutually_exclusive_group()
    who.add_argument('--claude', action='store_true', help='start Claude agents (needs a key)')
    who.add_argument('--claude-code', action='store_true', help='for work inside Claude Code')
    p.add_argument('--more-attempts', action='store_true')
    p.add_argument('--run-id', help=argparse.SUPPRESS)
    p.add_argument('--worker-option', action='append', default=[], help=argparse.SUPPRESS)
    p = add('status', 'states of the stages, open questions, what to do next')
    p.add_argument('--release', action='store_true', help='end the work of a Claude Code session')
    p = add('decide', 'record the user\'s answer to a question')
    p.add_argument('question')
    p.add_argument('option', help='one of the options, or "other"')
    p.add_argument('--text', default='')
    p.add_argument('--name', required=True, help='who decides')
    p = add('confirm', 'the user confirms items of the specification')
    p.add_argument('items', nargs='+', help='identifiers, or "all"')
    p.add_argument('--name', required=True)
    p = add('approve', 'the user approves the specification')
    p.add_argument('--hash', required=True, help='shown by "status"; the content that was read')
    p.add_argument('--name', required=True)
    p = add('allow', 'the user allows an action listed by "status"')
    p.add_argument('action', choices=['calibration', 'calibration_result', 'first_run', 'large_run',
                                       'consent'])
    for name, kind in (('scenario', str), ('runs', int), ('periods', int)):
        p.add_argument(f'--{name}', type=kind, help='for large_run: allow exactly the run that is '
                       'started with the same options, instead of all scenarios in full')
    p.add_argument('--name', required=True)
    add('conflicts', 'functions that you edited and the new specification changes too')
    p = add('resolve', 'choose a version of such a function')
    p.add_argument('function', help='as shown by "conflicts", e.g. "agents/firm.py: Firm.plans"')
    p.add_argument('choice', choices=['keep', 'new'])
    p.add_argument('--name', required=True)
    p = add('from-code', 'start a specification from the code of an imported model')
    p.add_argument('target', help='folder of the new project; the model itself is not changed')
    p.add_argument('--model', help='model file; default: the first one')
    p.add_argument('--scenarios', help='scenarios file; default: the first one')
    p = add('claude-setup', 'prepare the project for Claude Code alone')
    p.add_argument('--yes', action='store_true', help='write without asking')
    p.add_argument('--replace', action='store_true', help='also replace changed files (with backup)')
    add('mcp', 'server for Claude; started by Claude, not by people')
    commands.add_parser('hook', help='check of one action; started by Claude Code')
    return parser


def main(argv, find_project):
    """Run one command; ``find_project`` turns a name into a folder."""
    args = _parser().parse_args(argv)
    if args.command == 'hook':
        import os
        from . import guard
        return guard.command(os.environ.get('CLAUDE_PROJECT_DIR') or '.')
    root = Path(find_project(args.project, None))
    try:
        return globals()['_' + args.command.replace('-', '_')](root, args)
    except ProjectError as error:
        print(f'Error ({error.code}): {error}', file=sys.stderr)
        show(error.findings)
        return 1


def _from_code(root, args):
    from . import code_source
    from .projects import Project
    target = Path(args.target).expanduser().resolve()
    code_source.create(Project(root.name, root), target, args.model, args.scenarios)
    print(f'{target} is ready. Next: ecosimstudio allow {target} consent --name "Your name", then '
          f'ecosimstudio stage {target} intake --claude')
    return 0


def _check(root, args):
    from .tools import Toolbox
    if args.what == 'document':
        from . import documents
        findings = documents.check_inventory(root)
        result = {'ok': not any(f['severity'] == 'blocking' for f in findings), 'findings': findings}
    else:
        box = Toolbox(root)
        if args.what in ('accounting', 'facts'):
            execution = args.execution
            if not execution:
                done = [e['id'] for e in box.executions.list(box.project.name) if e['state'] == 'done']
                if not done:
                    raise ProjectError('UNKNOWN_EXECUTION', 'There is no finished run yet')
                execution = done[0]
            result = box.check_accounting(execution) if args.what == 'accounting' else \
                box.stylized_facts(execution)
            for f in result.get('facts', []) if not args.json else []:
                print(f'{f["code"]}  {f["verdict"]}: {f["fact"]}: {f["result"]} (target: {f["target"]})')
        else:
            result = getattr(box, {'spec': 'validate_spec', 'config': 'validate_config',
                                   'code': 'validate_code', 'tests': 'run_tests'}[args.what])()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        show(result['findings'], args.technical)
        print('No blocking finding' if result['ok'] else 'There are blocking findings')
    return 0 if result['ok'] else 1


def _run(root, args):
    from .tools import Toolbox
    box = Toolbox(root)
    started = box.start_run(args.scenario, args.runs, args.periods, args.seed, 'analyse')
    print(f'Execution {started["execution"]}, about {started["estimated_seconds"]} seconds')
    state = box.wait(started['execution'])
    if state == 'done':
        result = box.check_accounting(started['execution'])
        show(result['findings'])
        print('Finished; ' + ('the accounts close' if result['ok'] else 'the accounts do not close'))
        return 0 if result['ok'] else 1
    show(box.get_run_status(started['execution'])['findings'], True)
    print(f'State: {state}')
    return 1


def _calibrate(root, args):
    from .tools import Toolbox
    box = Toolbox(root)
    result = box.run_calibration(args.request)
    show(result['findings'])
    if 'execution' in result:  # a sweep, which runs the model
        execution = result['execution']
        print(f'Execution {execution}: {result["runs"]} runs, about {result["estimated_seconds"]} seconds')
        state = box.wait(execution)
        if state != 'done':
            show(box.get_run_status(execution)['findings'], True)
            print(f'State: {state}')
            return 1
        found = box.sweep_results(execution)
        print(f'{"parameter":<28}{"value":>12}  {"outcome":<32}{"mean":>14}{"deviation":>12}{"runs":>6}')
        for s in found['summary']:
            numbers = ['-' if s[k] is None else f'{s[k]:.5g}' for k in ('mean', 'std')]
            print(f'{s["parameter"]:<28}{s["value"]:>12g}  {s["outcome"]:<32}{numbers[0]:>14}{numbers[1]:>12}'
                  f'{s["runs"]:>6}')
        print(f'Table: {found["path"]}; report: {found["report"]}')
        return 0
    print(f'{result["result"]}; report: {result["report"]}')
    return 0


def _stage(root, args):
    from . import workflow
    if args.claude:
        agent = workflow.Worker(args.worker_option)
        workflow.stop_on_signal()
    else:
        agent = workflow.ClaudeCode() if args.claude_code else workflow.NoClaude()

    def echo(event):
        print(event['text'], flush=True)
    state = workflow.run_stage(root, args.stage, agent, args.run_id, echo, args.more_attempts)
    show(workflow.status(root)['details'].get(args.stage, {}).get('findings', []))
    if args.claude and not workflow.consent_given(root):
        print(f'{workflow.CONSENT}\nTo agree: ecosimstudio allow {args.project} consent --name "Your name"')
    print(f'State of "{args.stage}": {state}')
    return {'done': 0, 'needs_user': 2, 'running': 2}.get(state, 1)


def _status(root, args):
    from . import spec, workflow
    if args.release:
        workflow.release(root)
    state = workflow.status(root)
    for entry in state['stages']:
        print(f'{entry["stage"]:16} {entry["state"]}')
        details = state['details'].get(entry['stage'], {})
        if entry['state'] not in ('done', 'pending') and details.get('message'):
            print(f'    {details["message"]}')
    data = read_json(root / SPEC)
    if data:
        for issue in data['issues']:
            if issue['status'] == 'open':
                print(f'\nQuestion {issue["id"]}{" (must be answered)" if issue["blocking"] else ""}: '
                      f'{issue["question"]}')
                for o in issue['options']:
                    print(f'  {o["id"]}: {o["label"]}{" (recommended)" if o.get("recommended") else ""}'
                          + (f' -> {o["consequence"]}' if o.get('consequence') else ''))
        if spec.effective_state(data) != 'approved':
            print(f'\nThe specification is a draft. Hash: {spec.content_hash(data)}')
            show(spec.approval_obstacles(data))
    for need in state['approvals_needed']:
        print(f'\nWaits for permission ({need["action"]}): {need["text"]}')
        for v in need.get('values', []):
            number = v['value'].get('value', v['value'].get('dist'))
            number = f'{number:.10g}' if isinstance(number, float) else number
            print(f'  {v["variable"]} = {number}'
                  + (f' (document: {v["document_value"]})' if 'document_value' in v else ''))
        for note in need.get('notes', []) if need['action'] in ('calibration_result', 'large_run') else ():
            print(f'  ! {note}')
    print(f'\nNext stage: {state["next"] or "none, all are done"}')
    return 0


def _change_spec(root, change):
    from . import spec, workflow
    from .project import write_json
    if (workflow.lock_of(root) or {}).get('mode') == 'studio':
        raise ProjectError('BUSY', 'Wait until the current work has ended')
    data = spec.load(root)
    change(data)
    write_json(root / SPEC, data)


def _decide(root, args):
    from . import spec
    _change_spec(root, lambda d: spec.decide(d, args.question, args.option, args.name, args.text))
    print('Recorded')
    return 0


def _confirm(root, args):
    from . import spec
    ids = None if args.items == ['all'] else set(args.items)
    _change_spec(root, lambda d: spec.confirm(d, ids, args.name))
    print('Confirmed')
    return 0


def _approve(root, args):
    from . import workflow
    print(f'State: {workflow.approve(root, args.name, args.hash)}')
    return 0


def _allow(root, args):
    from . import workflow
    if args.action == 'consent':
        print(workflow.CONSENT)
        workflow.consent(root, args.name)
        return 0
    options = {k: getattr(args, k) for k in ('scenario', 'runs', 'periods')}
    if any(v is not None for v in options.values()):
        if args.action != 'large_run':
            raise ProjectError('BAD_INPUT', '--scenario, --runs and --periods belong to large_run')
        from .tools import Toolbox
        size = Toolbox(root).run_size(**options)
        workflow.allow(root, 'large_run', size['content'], args.name)
        print(f'Allowed: {size["runs"]} runs, about {size["seconds"] / 60:.0f} minutes. Start it with the '
              'same options')
        return 0
    needed = [n for n in workflow.approvals_needed(root) if n['action'] == args.action]
    if not needed:
        raise ProjectError('BAD_INPUT', 'Nothing of this kind waits for permission')
    for need in needed:
        workflow.allow(root, need['action'], need['content'], args.name)
        print(f'Allowed: {need["text"]}')
    return 0


def _conflicts(root, args):
    from . import revision, spec
    found = revision.conflicts(root, spec.require_approved(root))
    for c in found:
        print(f'{c["path"]}: {c["unit"]}   (changed: {", ".join(c["items"])})')
        for name, text in (('last written', c['base']), ('yours', c['mine']), ('new', c['new'])):
            print(f'--- {name}\n{text or "    (none)"}')
    print(f'{len(found)} functions to decide')
    return 1 if found else 0


def _resolve(root, args):
    from . import revision, spec, workflow
    if (workflow.lock_of(root) or {}).get('mode') == 'studio':
        raise ProjectError('BUSY', 'Wait until the current work has ended')
    path, _, unit = args.function.partition(': ')
    model = spec.require_approved(root)
    for c in revision.conflicts(root, model):
        if (c['path'], c['unit']) == (path, unit):
            revision.resolve(root, model, path, unit, args.choice, args.name, revision.version_of(c))
            print('Recorded')
            return 0
    raise ProjectError('BAD_INPUT', f'There is no conflict for "{args.function}"')


def _claude_setup(root, args):
    from . import claude_setup
    new, different = claude_setup.setup(root)
    print(f'Files for {root}:')
    for path in new:
        print(f'  new      {path}')
    for path in different:
        print(f'  {"replace " if args.replace else "keep    "} {path} (exists with other contents)')
    version = claude_setup.claude_version()
    if version is None:
        print('Claude Code was not found on this computer. See https://code.claude.com')
    elif version < claude_setup.MINIMUM:
        print('Your Claude Code is too old: the checks could be skipped when they fail. At least '
              + '.'.join(map(str, claude_setup.MINIMUM)) + ' is needed')
        return 1
    if not new and not (different and args.replace):
        print('Nothing to do')
        return 0
    if not args.yes and input('Write these files? [y/N] ').strip().lower() not in ('y', 'yes'):
        print('Nothing was written')
        return 1
    claude_setup.setup(root, write=True, replace=args.replace)
    print('Done. Open the folder in Claude Code. The limits are weaker there if you allow a shell.')
    return 0


def _mcp(root, args):
    try:
        from .tools import mcp_server
    except ImportError:
        print('Install the Claude functions first: pip install "ecosim-studio[claude]"',
              file=sys.stderr)
        return 1
    return mcp_server.main(root)
