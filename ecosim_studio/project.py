"""Files of a specification project: paths, hashes, safe writing, schemas, findings."""
import copy
import datetime as dt
import functools
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = 'docs/model_spec.json'
INVENTORY = 'docs/extraction/inventory.json'
STATE = '.ecosimstudio'
STAGES = ('intake', 'formalize', 'check', 'approve', 'generate_config', 'generate_code',
          'calibrate', 'verify', 'run_analyse')


class ProjectError(Exception):
    """An action that is not possible; ``code`` as in the MCP tools."""

    def __init__(self, code, message, findings=()):
        super().__init__(message)
        self.code, self.findings = code, list(findings)


def now():
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec='seconds')


def finding(code, severity, message, items=(), **extra):
    """One finding in economic terms (economic_message of common.schema.json)."""
    return {'code': code, 'severity': severity, 'message': message, 'items': list(items),
            **{k: v for k, v in extra.items() if v is not None}}


def blocking(findings):
    return [f for f in findings if f['severity'] == 'blocking']


def digest(data):
    """Fingerprint of bytes, text or JSON data."""
    if not isinstance(data, (bytes, str)):
        data = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    if isinstance(data, str):
        data = data.encode('utf-8')
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def write_text(path, text):
    """Write through a temporary file, so that no reader sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(text, encoding='utf-8', newline='\n')
    os.replace(tmp, path)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def read_json(path, default=None):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return default
    return json.loads(text)


def backup(root, relative, kind):
    """Copy a file to .studio_backups/ before it is replaced."""
    source = Path(root) / relative
    if source.is_file():
        stamp = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        target = Path(root) / '.studio_backups' / f'{stamp}_{kind}_{relative.replace("/", "__")}'
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source, target)


def set_length(scenario, runs=None, periods=None):
    """Other runs and periods for a scenario of scenarios.json. The framework refuses a change
    of a value after the last period, so a shorter scenario leaves it out."""
    parameters = scenario['scenario_parameters']
    parameters['no_of_runs'] = runs or parameters['no_of_runs']
    if periods:
        parameters['no_of_steps'] = periods
        if 'changes' in scenario:
            scenario['changes'] = [c for c in scenario['changes'] if c['step'] < periods]


def is_spec_project(root):
    root = Path(root)
    return (root / SPEC).is_file() or (root / STATE).is_dir()


# ----------------------------------------------------------------------
# schemas
# ----------------------------------------------------------------------

@functools.lru_cache(maxsize=None)
def _validator(name, definition=None):
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    registry = Registry()
    for path in (HERE / 'schemas').glob('*.json'):
        resource = Resource.from_contents(json.loads(path.read_text(encoding='utf-8')))
        registry = registry.with_resources([(path.name, resource), (resource.id(), resource)])
    schema = {'$ref': f'https://ecosimstudio.local/schemas/{name}.schema.json'
              + (f'#/$defs/{definition}' if definition else '')}
    return Draft202012Validator(schema, registry=registry,
                                format_checker=Draft202012Validator.FORMAT_CHECKER)


def _place(data, path):
    """Readable place of an error: names instead of positions in lists."""
    words, item = [], None
    for key in path:
        data = data[key]
        if isinstance(key, int):
            name = isinstance(data, dict) and (data.get('id') or data.get('variable'))
            words.append(str(name or key + 1))
            item = name or item
        else:
            words.append(str(key))
    return ' > '.join(words) or 'file', item


def _deepest(error):
    """The useful part of a failed "one of" or "all of"."""
    while error.context:
        branches = [e for e in error.context if not (e.validator == 'const' and e.path)]
        error = max(branches or error.context, key=lambda e: len(e.absolute_path))
    return error


def schema_findings(name, data, code='ST-01', definition=None, limit=50):
    errors = sorted(_validator(name, definition).iter_errors(data),
                    key=lambda e: [str(p) for p in e.absolute_path])
    findings = []
    for error in errors[:limit]:
        error = _deepest(error)
        place, item = _place(copy.copy(data), error.absolute_path)
        findings.append(finding(code, 'blocking', f'{place}: {_plain(error)}',
                                [item] if isinstance(item, str) else [],
                                technical=f'{name}: {error.message}'[:500]))
    return findings


def _plain(error):
    value = error.validator_value
    if error.validator == 'required':
        missing = [k for k in value if k not in error.instance]
        return f'missing: {", ".join(missing)}'
    if error.validator == 'additionalProperties':
        return f'unknown entry ({error.message.split("(")[-1].rstrip(")")})'
    if error.validator == 'enum':
        return f'"{error.instance}" is not one of: {", ".join(map(str, value))}'
    if error.validator == 'type':
        return f'has the wrong kind of value; expected {value}'
    if error.validator == 'pattern':
        return f'"{error.instance}" is not a valid name'
    return error.message[:200]


# ----------------------------------------------------------------------
# approvals of the user, other than that of the specification
# ----------------------------------------------------------------------

REMOVED = f'{STATE}/removed_files.json'  # files of the document that the user does not want to use
APPROVALS = f'{STATE}/approvals.json'


def removed(root):
    """{path: was it without use} of the files that the user has removed; they are still on the disk."""
    known = read_json(Path(root) / REMOVED) or {}
    return {p: unused for p, unused in known.items() if (Path(root) / p).is_file()}


def approved(root, action, content):
    """Did the user approve exactly this content for this action?"""
    entry = (read_json(Path(root) / APPROVALS) or {}).get(action, {})
    return digest(content) in entry


def record_approval(root, action, content, person):
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'An approval needs the name of the person')
    data = read_json(Path(root) / APPROVALS) or {}
    data.setdefault(action, {})[digest(content)] = {
        'by': person.strip(), 'at': now(), 'content': content}
    write_json(Path(root) / APPROVALS, data)
