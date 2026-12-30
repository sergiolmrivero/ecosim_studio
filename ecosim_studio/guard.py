"""What each Claude agent may read and write. The hook of both working modes.

``refusal`` decides before an action, ``after_write`` checks after it. The
worker calls them directly; Claude Code calls ``ecosimstudio hook``. This
protects against mistakes. It is not a wall against a determined attacker.
"""
import fnmatch
import json
import sys
from pathlib import Path

from . import generate, validation
from .project import (HERE, INVENTORY, SPEC, STATE, ProjectError, approved, digest, read_json,
                      removed, schema_findings, write_json)
from . import spec as specification
from .spec import Spec

ROLES = ('document-reader', 'model-reviewer', 'code-generator', 'verifier', 'calibrator')
WRITE = {
    'document-reader': ('docs/extraction/inventory.json', SPEC),
    'model-reviewer': (SPEC,),
    'code-generator': ('agents/*.py', 'spaces/*.py', 'tests/*.py', 'analisys/*.py',
                       'calibration/*.py', f'{STATE}/proposals/*.py'),
    'verifier': ('tests/*.py', 'results/verification/*', 'results/reports/*'),
    'calibrator': ('calibration/requests/*.json', 'calibration/reports/*.md'),
    None: ('docs/*', 'agents/*', 'spaces/*', 'tests/*', 'analisys/*', 'calibration/*',
           'results/*', 'papers/*', 'README.md'),
}
HIDDEN = {'code-generator': ('docs/source', 'docs/extraction')}
PACKAGED = HERE / 'claude'


def role_of(name):
    """Role from the name of a subagent, e.g. 'ecosimstudio:verifier'; None: main session."""
    if not name:
        return None
    name = name.split(':')[-1]
    return name if name in ROLES else 'other'


def _inside(root, text):
    """Path relative to the project after following links, or None if outside."""
    root = Path(root).resolve()
    path = Path(text).expanduser()
    path = (path if path.is_absolute() else root / path).resolve()
    if path == root:
        return ''
    return path.relative_to(root).as_posix() if root in path.parents else None


def refusal(root, role, tool, arguments):
    """None if the action is allowed, or the reason why it is refused."""
    if role == 'other':
        return 'Only the agents of EcoSimStudio work in this project'
    if tool in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit'):
        return _write_refusal(root, role, tool, arguments)
    if tool in ('Read', 'Grep', 'Glob'):
        return _read_refusal(root, role, tool, arguments)
    return None


def _read_refusal(root, role, tool, arguments):
    text = arguments.get('file_path') or arguments.get('path') or '.'
    pattern = arguments.get('pattern', '') if tool == 'Glob' else arguments.get('glob') or ''
    if '..' in Path(pattern).parts or Path(pattern).is_absolute() or pattern.startswith('~'):
        return 'Search only inside the project'
    relative = _inside(root, text)
    if relative is None:
        path = Path(text).expanduser()
        whole = path.resolve()
        if path.is_absolute() and {PACKAGED, HERE / 'schemas'} & {whole, *whole.parents}:
            return None  # reference texts of the skills, and the file formats
        return f'{text} is outside the project'
    for path in removed(root):
        if relative == path:
            return f'The user has removed {path} from the document. Do not use it'
        if tool == 'Grep' and (relative == '' or path.startswith(relative + '/')):
            return f'The user has removed {path} from the document. Search in single files or in other folders'
    for hidden in HIDDEN.get(role, ()):
        if relative == hidden or relative.startswith(hidden + '/'):
            return f'The {role} works from the approved specification, not from the document'
        if tool == 'Grep' and (relative == '' or hidden.startswith(relative + '/')):
            return f'Search in a folder that does not contain {hidden}/, for example agents/'
    return None


def _write_refusal(root, role, tool, arguments):
    text = arguments.get('file_path') or arguments.get('notebook_path')
    if not text:
        return 'No file is named'
    if tool not in ('Write', 'Edit'):
        return f'Use Write or Edit instead of {tool}'
    relative = _inside(root, text)
    if relative is None:
        return f'{text} is outside the project'
    handover = fnmatch.fnmatchcase(relative, f'{STATE}/handoff/*.json')
    if role and handover:
        return None
    if not any(fnmatch.fnmatchcase(relative, p) for p in WRITE[role]):
        places = ', '.join(WRITE[role])
        return f'The {role or "main session"} may not write {relative}. Allowed: {places}'
    if role is None and relative.startswith('docs/source/'):
        return 'The user\'s document is never changed'
    try:
        old, new = _contents(Path(root) / relative, tool, arguments)
    except ValueError as error:
        return str(error)
    if relative == SPEC:
        return _spec_refusal(role, old, new)
    if relative == INVENTORY:
        return _json(new)[1]
    if relative.endswith('.py'):
        return _code_refusal(root, role, relative, old, new)
    return None


def _contents(path, tool, arguments):
    """(text before, text after) of a write."""
    old = path.read_text(encoding='utf-8') if path.is_file() else None
    if tool == 'Write':
        return old, arguments.get('content', '')
    if old is None:
        raise ValueError('The file does not exist')
    before, after = arguments.get('old_string', ''), arguments.get('new_string', '')
    if not before or before not in old:
        raise ValueError('The text to replace is not in the file')
    return old, old.replace(before, after, -1 if arguments.get('replace_all') else 1)


def _json(text):
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, f'After this change the file would not be valid JSON: {error}'
    return (data, None) if isinstance(data, dict) else (None, 'The file must hold an object')


PARTS = ('agents', 'variables', 'equations', 'markets', 'transactions', 'phases')


def _spec_refusal(role, old_text, new_text):
    """Decisions, confirmations and the approval belong to the user."""
    new, problem = _json(new_text)
    if problem:
        return problem
    old = _json(old_text)[0] if old_text else None
    old = old or {}
    if role == 'model-reviewer':
        changed = [k for k in {**old, **new} if k != 'issues' and old.get(k) != new.get(k)]
        if changed:
            return f'The model reviewer may change only "issues", not {", ".join(changed)}'
    if new.get('approval') not in (old.get('approval'), {'state': 'draft'}):
        return 'Only the user approves a specification. Use {"state": "draft"}'

    def listed(data, part):
        items = data.get(part)
        return {i.get('id'): i for i in items if isinstance(i, dict)} \
            if isinstance(items, list) else {}
    issues, before = listed(new, 'issues'), listed(old, 'issues')
    for name, issue in issues.items():
        settled = issue.get('status') != 'open' or 'decision' in issue
        if settled and issue != before.get(name):
            return f'Only the user decides a question ({name}). Leave its status "open"'
    for name, issue in before.items():
        if issue.get('status') != 'open' and issues.get(name) != issue:
            return f'The question {name} is already decided and must stay as it is'
    for part in PARTS:
        earlier = listed(old, part)
        for name, item in listed(new, part).items():
            source = item.get('provenance') or {}
            status = source.get('status') if isinstance(source, dict) else None
            if status == 'confirmed' and item != earlier.get(name):
                return (f'{name}: only the user confirms an item. A changed item is "read" or '
                        '"inferred" again')
            if status == 'decided' and before.get(source.get('issue'), {}).get('status') != 'decided':
                return f'{name}: "decided" needs a question that the user has decided'
    return None


def _code_refusal(root, role, relative, old, new):
    """Fixed parts, and functions that the user has written or changed."""
    fixed = {p.relative_to(generate.TEMPLATE).as_posix() for p in generate.TEMPLATE.rglob('*.py')}
    if relative in fixed or relative == generate.MODEL_DATA or relative.endswith('__init__.py') \
            or relative == 'tests/test_equations.py':
        return f'{relative} is a fixed part, written by the program. Report a finding instead'
    if old is None:
        return None
    changed = edited_functions(root, relative, old)
    try:
        have = generate.units(new)
        previous = generate.units(old)
    except SyntaxError as error:
        return f'After this change Python could not read the file: line {error.lineno}: {error.msg}'
    for name in _finished(root, role, relative):
        if name in previous and (name not in have or not _same(new, have[name], old, previous[name])):
            return (f'{name} in {relative} is finished and does not depend on this change of the '
                    'specification. Leave it as it is. If it is wrong, report a finding')
    if changed:
        _mark_edited(root, relative, {n: previous[n] for n in changed})
    for name in changed:
        if name not in have or not _same(new, have[name], old, previous[name]):
            unit = {'path': relative, 'unit': name, 'code': _print(previous[name])}
            if not approved(root, 'replace_function', unit):
                return (f'The user has changed {name} in {relative}. It is not replaced without '
                        'their permission. Report the conflict')
    return None


def _finished(root, role, relative):
    """Functions that the present job must leave alone (GEN-06)."""
    if role != 'code-generator':
        return ()
    from . import workflow
    job = workflow.current_job(root) or {}
    return job.get('finished', {}).get(relative, ())


def _print(node):
    import ast
    return digest(ast.dump(node))


def _same(text, node, other_text, other_node):
    """Is it the same function, with the same comments? Spacing does not matter."""
    return _print(node) == _print(other_node) and \
        generate.remarks(generate.segment(text, node)) == \
        generate.remarks(generate.segment(other_text, other_node))


def _mark_edited(root, relative, nodes):
    """Remember the user's functions, so that later writes of an agent do not hide them."""
    path = Path(root) / generate.MANIFEST
    manifest = read_json(path)
    entry = next(f for f in manifest['files'] if f['path'] == relative)
    before = {u['name']: u['depends_on'] for u in entry['units']}
    entry['units'] = [u for u in entry['units'] if u['name'] not in nodes] + [
        {'name': n, 'spec_items': sorted(before.get(n, {})), 'depends_on': before.get(n, {}),
         'written': _print(node), 'edited_by_user': True} for n, node in nodes.items()]
    write_json(path, manifest)


def keep_edits(root, spec=None):
    """Note the user's functions in the manifest before the program writes into their files.

    With ``spec``, functions without a note of what they depend on get one: the user wrote them
    for this specification, or has just seen the checks pass with it.
    """
    root = Path(root)
    for file in (read_json(root / generate.MANIFEST) or {'files': []})['files']:
        path = file['path']
        if not path.startswith(('agents/', 'spaces/')) or not (root / path).is_file():
            continue
        text = (root / path).read_text(encoding='utf-8')
        names = edited_functions(root, path, text)
        known = {u['name']: u for u in file['units']}
        nodes = generate.units(text) if names else {}
        if any(known.get(n, {}).get('written') != _print(nodes[n])
               or not known[n].get('edited_by_user') for n in names):
            _mark_edited(root, path, {n: nodes[n] for n in names})
        if spec and any(not known.get(n, {}).get('depends_on') for n in names):
            generate.record_use(root, spec, {f'{path}: {n}' for n in names
                                             if not known.get(n, {}).get('depends_on')})


def edited_functions(root, relative, text=None):
    """Functions that differ, also in a comment, from what the program or an agent last wrote."""
    root = Path(root)
    manifest = read_json(root / generate.MANIFEST) or {'files': []}
    entry = next((f for f in manifest['files'] if f['path'] == relative), None)
    if entry is None:
        return []
    if not entry['units'] and text is not None and entry.get('written') == digest(text):
        return []  # as an agent wrote it; older manifests list no functions of tests and markets
    text = (root / relative).read_text(encoding='utf-8') if text is None else text
    known = {u['name']: u['written'] for u in entry['units'] if not u.get('edited_by_user')}
    try:
        nodes = generate.units(text)
    except SyntaxError:
        return []
    base = generate.base_texts(root, relative)
    return [n for n, node in nodes.items() if not generate.is_stub(node)
            and (known.get(n) != _print(node) or n in base and
                 generate.remarks(base[n]) != generate.remarks(generate.segment(text, node)))]


def after_write(root, role, tool, arguments):
    """Quick checks of the written file; returns a text for the agent, or None."""
    if tool not in ('Write', 'Edit'):
        return None
    root = Path(root)
    relative = _inside(root, arguments.get('file_path', ''))
    findings = []
    if relative == SPEC:
        data = specification.load(root)
        findings = specification.check(data)
    elif relative == INVENTORY:
        findings = schema_findings('document-inventory', read_json(root / INVENTORY))
    elif relative and relative.endswith('.py') and (root / SPEC).is_file() and \
            not relative.startswith(f'{STATE}/'):
        spec = Spec(specification.load(root))
        generate.save_manifest(root, spec, only=relative)
        findings = [f for f in validation.check_code(root, spec, [relative])
                    if 'not written yet' not in f['message']]
    findings = [f for f in findings if f['severity'] == 'blocking']
    if not findings:
        return None
    lines = [f'- {f["code"]}: {f["message"]}' + (f' ({f["technical"]})' if f.get('technical') else '')
             for f in findings[:10]]
    more = f'\n({len(findings) - 10} more)' if len(findings) > 10 else ''
    return 'Checks after writing found:\n' + '\n'.join(lines) + more


# ----------------------------------------------------------------------
# command for Claude Code: ecosimstudio hook   (JSON in, JSON out)
# ----------------------------------------------------------------------

def answer(root, data):
    """The answer to one hook event of Claude Code or the Agent SDK."""
    event = data.get('hook_event_name')
    role = role_of(data.get('agent_type'))
    tool, arguments = data.get('tool_name', ''), data.get('tool_input') or {}
    if event == 'PreToolUse':
        reason = refusal(root, role, tool, arguments)
        if reason:
            return {'hookSpecificOutput': {'hookEventName': event, 'permissionDecision': 'deny',
                                           'permissionDecisionReason': reason}}
    elif event == 'PostToolUse':
        text = after_write(root, role, tool, arguments)
        if text:
            return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}
    elif event in ('Stop', 'SubagentStop') and role and not data.get('stop_hook_active'):
        from . import workflow
        problem = workflow.handover_problem(root)
        if problem:
            return {'decision': 'block', 'reason': problem}
    return {}


def command(root):
    try:
        print(json.dumps(answer(root, json.load(sys.stdin))))
        return 0
    except (ProjectError, OSError, ValueError, KeyError, TypeError) as error:
        print(f'The check of EcoSimStudio failed, so the action is refused: {error}', file=sys.stderr)
        return 2  # refuses the action
