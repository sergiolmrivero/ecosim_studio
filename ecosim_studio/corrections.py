"""The user compares what was read with the document, and corrects it."""
from pathlib import Path

from . import documents, expressions, spec as specification, workflow
from .project import INVENTORY, SPEC, ProjectError, read_json, write_json

FIELDS = ('name', 'latex', 'cases', 'inputs', 'examples', 'notes')


def _plain(latex):
    """A formula without spacing, to compare two copies of it."""
    for text in ('\\,', '\\;', '\\:', '\\!', '\\quad', ' ', '\n'):
        latex = latex.replace(text, '')
    return latex.rstrip('.,;')


def _same_place(a, b):
    if a['format'] != b['format'] or a['document'] != b['document']:
        return False
    if a['format'] == 'pdf':
        return a['page'] == b['page'] and bool(a.get('equation_number')) and \
            a['equation_number'] == b.get('equation_number')
    return a['file'] == b['file'] and a['line_start'] <= b.get('line_end', b['line_start']) and \
        b['line_start'] <= a.get('line_end', a['line_start'])


def links(inventory, spec):
    """{item of the inventory: equation made from it}, where this is certain."""
    if not inventory or not spec:
        return {}
    items = [i for i in inventory['items'] if i['type'] == 'equation']
    found, equations = {}, {e['id']: e for e in spec['equations']}
    for item in items:
        used = [u.split(' ')[-1] for u in item.get('used_in', [])]
        named = [u for u in used if u in equations]
        if len(named) == 1:
            found[item['id']] = named[0]
    for e in spec['equations']:
        if e['id'] in found.values():
            continue
        near = [i for i in items if i['id'] not in found and any(
            _same_place(a, b) for a in i['locations'] for b in e['provenance'].get('locations', []))]
        exact = [i for i in near if _plain(i['content']) in
                 (_plain(e['latex']), _plain(e.get('source_latex', '')))]
        for candidates in (exact, near):
            if len(candidates) == 1:
                found[candidates[0]['id']] = e['id']
                break
    return found


def _inventory(root):
    data = read_json(Path(root) / INVENTORY)
    if data is None:
        raise ProjectError('NOT_FOUND', 'The document has not been read yet')
    return data


def accept(root, ids, person):
    """The user has compared these items; without ``ids`` all that were read without any doubt."""
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A confirmation needs the name of the person')
    data, valid = _inventory(root), workflow.finished(root)
    unknown = set(ids or ()) - {i['id'] for i in data['items']}
    if unknown:
        raise ProjectError('BAD_INPUT', f'There is no item {", ".join(sorted(unknown))}')
    for item in data['items']:
        if item.get('user_check', 'pending') == 'pending' and (
                item['id'] in ids if ids is not None else item['confidence'] == 'high'):
            item['user_check'] = 'accepted'
    write_json(Path(root) / INVENTORY, data)
    workflow.still_valid(root, {'formalize'} & set(valid))


def correct(root, item_id, before, content, person, equation=None):
    """The user corrects how an item was read. ``equation``: the equation made from it, corrected
    in the same way ({'before': ..., 'latex': ..., 'cases': ..., 'examples': ...})."""
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A correction needs the name of the person')
    root, data = Path(root), _inventory(root)
    item = next((i for i in data['items'] if i['id'] == item_id), None)
    if item is None or item['content'] != before:
        raise ProjectError('CONFLICT', 'This item was changed meanwhile. Look at it again')
    if not isinstance(content, str) or not content.strip():
        raise ProjectError('BAD_INPUT', 'The text is empty')
    spec, valid = read_json(root / SPEC), workflow.finished(root)
    linked = links(data, spec).get(item_id)
    if linked and not equation:
        raise ProjectError('BAD_INPUT', f'The equation {linked} was made from this item. Correct its '
                           'calculation too')
    if linked:
        save_equation(root, linked, equation.get('before'), {**equation, 'latex': content}, person,
                      reading=True)
        item['used_in'] = sorted({*item.get('used_in', []), linked})
    item.update(content=content.strip(), user_check='corrected')
    write_json(root / INVENTORY, data)
    if linked:  # the specification has the correction already
        workflow.still_valid(root, {'formalize'} & set(valid))


def save_equation(root, name, before, fields, person, reading=False):
    """The user changes an equation. ``reading``: the document says this; otherwise the model now
    differs from the document, and the printed equation is kept beside it."""
    if not person.strip():
        raise ProjectError('BAD_INPUT', 'A correction needs the name of the person')
    data = specification.load(root)
    place = next((n for n, e in enumerate(data['equations']) if e['id'] == name), None)
    if place is None or data['equations'][place] != before:
        raise ProjectError('CONFLICT', 'This equation was changed meanwhile. Look at it again')
    old = data['equations'][place]
    new = {**old, **{k: fields[k] for k in FIELDS if k in fields}}
    if not reading and _plain(new['latex']) != _plain(old['latex']) and \
            old['provenance'].get('locations'):
        new.setdefault('source_latex', old['latex'])
    new['provenance'] = {**old['provenance'], 'status': 'confirmed'}
    data['equations'][place] = new
    problems = [f for f in specification.check(data) if f['severity'] == 'blocking'
                and (f['code'] in ('ST-01', 'ST-02') or name in f['items'] and f['code'] == 'CS-19')]
    if problems:
        raise ProjectError('BAD_INPUT', 'The equation cannot be saved like this', problems)
    write_json(Path(root) / SPEC, data)


def calculate(cases, samples):
    """[{'value': ...} or {'error': ...}] of an equation that is being edited."""
    found = []
    for values in samples[:50]:
        try:
            result = expressions.calculate_cases(cases, values)
            found.append({'value': float(result)})
        except (expressions.ExpressionError, OverflowError, KeyError, TypeError) as error:
            found.append({'error': str(error)})
    return found


def source_lines(root, file, start, end, around=6):
    """Lines of a file of the document, with some lines before and after."""
    path = (Path(root) / file).resolve()
    if not documents._is_source(root, path) or not path.is_file() or \
            path.suffix.lower() not in documents.TEXT | documents.code_source.SUFFIXES:
        raise ProjectError('NOT_FOUND', 'There is no such file in the document')
    lines = documents._text(path).split('\n')
    first = max(1, start - around)
    return {'file': file, 'first': first, 'start': start, 'end': end,
            'lines': lines[first - 1:end + around]}
