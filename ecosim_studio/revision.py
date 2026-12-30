"""Changes after the code exists: what the user edited, what the specification changed.

Each function has up to three versions: ``base``, last written by the program or an agent;
``mine``, on disk; and ``new``, written for the changed specification. A function that the
user has edited is never overwritten: a code generator writes the new version as a proposal in
``.ecosimstudio/proposals/``, and the user chooses. See decision 012.
"""
import ast
import difflib
import textwrap
from pathlib import Path

from . import generate, guard
from .project import (STATE, ProjectError, backup, digest, read_json, record_approval, write_json,
                      write_text)

PROPOSALS = f'{STATE}/proposals'
INDEX = f'{PROPOSALS}/index.json'


def _logic(text):
    """A function without its description and spacing; None if there is no text."""
    if not text:
        return None
    node = ast.parse(textwrap.dedent(text)).body[0]
    if ast.get_docstring(node) is not None:
        node.body = node.body[1:]
    return ast.dump(node)


def _proposal(root, path, name):
    file = Path(root) / PROPOSALS / path
    if not file.is_file():
        return None
    source = file.read_text(encoding='utf-8')
    try:
        node = generate.units(source).get(name)
    except SyntaxError:
        return None
    return generate.segment(source, node) if node and not generate.is_stub(node) else None


def conflicts(root, spec):
    """Edited functions whose items have changed: [{'path', 'unit', 'items', 'base', 'mine',
    'new', 'removed'}]. ``new`` is None until a code generator has written it."""
    found, index = [], read_json(Path(root) / INDEX) or {}
    for path, unit, removed in generate.changed_units(root, spec):
        if not unit['edited']:
            continue
        name = unit['name']
        source = (Path(root) / path).read_text(encoding='utf-8')
        node = generate.units(source)[name]
        version = digest(generate.used_items(spec, path, name, node))
        found.append({'path': path, 'unit': name, 'items': unit['items'], 'removed': removed,
                      'base': generate.base_texts(root, path).get(name),
                      'mine': generate.segment(source, node), 'version': version,
                      'new': _proposal(root, path, name)
                      if index.get(f'{path}: {name}') == version else None})
    return found


def to_decide(root, spec):
    """The conflicts that the user can decide now."""
    return [c for c in conflicts(root, spec) if c['new'] or c['removed']]


def prepare(root, spec):
    """Empty functions in the proposals for conflicts without a new version."""
    root, index = Path(root), read_json(Path(root) / INDEX) or {}
    skeletons, waiting = generate.skeletons(spec), {}
    for c in conflicts(root, spec):
        if not c['new'] and not c['removed']:
            waiting.setdefault(c['path'], []).append(c)
    for path, items in waiting.items():
        target = root / PROPOSALS / path
        source = target.read_text(encoding='utf-8') if target.is_file() else None
        for c in items:
            key, name = f'{c["path"]}: {c["unit"]}', c['unit']
            if source and index.get(key) == c['version'] and name in generate.units(source):
                continue  # begun and not finished
            text = _stub(skeletons.get(path), c)
            if source is None:
                source = _header(skeletons.get(path) or c['mine'], name)
            elif name in generate.units(source):
                source = generate.splice(source, name, '')
            source = source.rstrip('\n').removesuffix('    pass').rstrip('\n') + f'\n\n{text}\n'
            index[key] = c['version']
        write_text(target, source)
        write_json(root / INDEX, index)


def _header(skeleton, name):
    """Imports and class line of the file, without functions."""
    cls = name.split('.')[0]
    lines = []
    for line in skeleton.split('\n'):
        if line.startswith(f'class {cls}'):
            return '\n'.join([*lines, line, '    """New versions; the user decides about them."""', ''])
        lines.append(line)
    return f'class {cls}:\n    """New versions; the user decides about them."""\n'


def _stub(skeleton, conflict):
    name = conflict['unit']
    if skeleton and name in (nodes := generate.units(skeleton)):
        return generate.segment(skeleton, nodes[name])
    node = ast.parse(textwrap.dedent(conflict['mine'])).body[0]
    node.body = [*(node.body[:1] if ast.get_docstring(node) is not None else []),
                 ast.parse(f'raise NotImplementedError({name!r})').body[0]]
    return textwrap.indent(ast.unparse(node), '    ')


def unwritten(root, spec):
    """['.ecosimstudio/proposals/agents/firm.py: Firm.firm_plans', ...] for a code generator."""
    return [f'{PROPOSALS}/{c["path"]}: {c["unit"]}' for c in conflicts(root, spec)
            if not c['new'] and not c['removed']]


def settle(root, spec):
    """Conflicts that need no question: the new version is that of the user, or the old one."""
    for c in to_decide(root, spec):
        if c['removed']:
            continue
        if _logic(c['new']) == _logic(c['mine']):
            _forget(root, c, spec, edited=False)
        elif _logic(c['new']) == _logic(c['base']):
            _forget(root, c, spec, edited=True)


def _forget(root, conflict, spec, edited):
    """The conflict is settled; what was offered is the version to compare with next time."""
    path, name = conflict['path'], conflict['unit']
    key = f'{path}: {name}'
    generate.record_use(root, spec, {key}, edited)
    if conflict['new']:
        write_json(Path(root) / generate.BASE / f'{path}.json',
                   {**generate.base_texts(root, path), name: conflict['new']})
    index = read_json(Path(root) / INDEX) or {}
    index.pop(key, None)
    write_json(Path(root) / INDEX, index)


def write_function(root, spec, path, name, text):
    """Put one function into a file, with a backup; the user's other edits stay marked."""
    root = Path(root)
    guard.keep_edits(root)
    source = (root / path).read_text(encoding='utf-8')
    backup(root, path, 'code')
    write_text(root / path, generate.splice(source, name, text))
    generate.save_manifest(root, spec, only=path)


def resolve(root, spec, path, unit, choice, person, version, text=''):
    """The user's decision: 'keep' mine, take the 'new' one, or 'edit' a combination."""
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A decision needs the name of the person')
    conflict = next((c for c in conflicts(root, spec) if (c['path'], c['unit']) == (path, unit)), None)
    if conflict is None or version_of(conflict) != version:
        raise ProjectError('CONFLICT', 'This function was changed meanwhile. Look at it again')
    if choice == 'new':
        if not conflict['new'] and not conflict['removed']:
            raise ProjectError('NOT_READY', 'The new version is not written yet. Start "Generate the '
                               'code", or keep your version')
        write_function(root, spec, path, unit, conflict['new'] or '')
        if not conflict['removed']:
            _forget(root, conflict, spec, edited=False)
    elif conflict['removed']:
        raise ProjectError('BAD_INPUT', 'The specification no longer has this part, so its function '
                           'cannot stay. A copy is kept in .studio_backups/')
    elif choice == 'edit':
        indent = '    ' if '.' in unit else ''
        text = textwrap.indent(textwrap.dedent(text.strip('\n')), indent)
        try:
            nodes = ast.parse(textwrap.dedent(text)).body
        except SyntaxError as error:
            raise ProjectError('BAD_INPUT', f'Python cannot read line {error.lineno}: {error.msg}') from None
        if len(nodes) != 1 or not isinstance(nodes[0], ast.FunctionDef) or \
                nodes[0].name != unit.split('.')[-1]:
            raise ProjectError('BAD_INPUT', f'The text must be the one function {unit.split(".")[-1]}')
        write_function(root, spec, path, unit, text)
        _forget(root, conflict, spec, edited=True)
    elif choice == 'keep':
        _forget(root, conflict, spec, edited=True)
    else:
        raise ProjectError('BAD_INPUT', 'Choose "keep", "new" or "edit"')
    record_approval(root, 'function_version', {'path': path, 'unit': unit, 'choice': choice,
                                               'version': version}, person)


def compare(old, new):
    """Differences between two versions of a function, or None if one is missing."""
    if not old or not new:
        return None
    return '\n'.join(list(difflib.unified_diff(old.split('\n'), new.split('\n'), lineterm='',
                                               n=30))[2:])


def version_of(conflict):
    """Identifies what the user has seen."""
    return digest([conflict['mine'], conflict['new']])


def kept_equations(root, spec, all_own=False):
    """Equations whose function the user has changed; with ``all_own`` also those the user wrote."""
    root, found = Path(root), set()
    for owner in {e['owner'] for e in spec.data['equations']}:
        path = f'agents/equations/{owner}.py'
        if (root / path).is_file():
            source = (root / path).read_text(encoding='utf-8')
            edited = guard.edited_functions(root, path, source)
            if edited:
                nodes, before = generate.units(source), generate.base_texts(root, path)
                found |= {generate.equation_of(nodes[n]) for n in edited if all_own or n in before}
    return found - {None}
