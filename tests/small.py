"""The small monetary economy, ready at each point of the workflow (test helper)."""
import json
import shutil
from pathlib import Path

from ecosim_studio import documents, generate, guard, spec, validation
from ecosim_studio.project import SPEC, digest, record_approval, write_json

SMALL = Path(__file__).resolve().parent / 'small_model'
CODE = SMALL / 'code'
TEX = 'docs/source/model.tex'


def read_spec(status='confirmed'):
    """The reference specification; ``status`` 'read' gives it as an agent writes it."""
    data = json.loads((SMALL / SPEC).read_text(encoding='utf-8'))
    if status != 'confirmed':
        def change(value):
            if isinstance(value, dict):
                if value.get('status') == 'confirmed' and 'confidence' in value:
                    value['status'] = status if value.get('locations') else 'inferred'
                    if value['status'] == 'inferred':
                        value.setdefault('note', 'Needed to run the model')
                for v in value.values():
                    change(v)
            elif isinstance(value, list):
                for v in value:
                    change(v)
        change(data)
    return data


def inventory(root):
    """What a document reader would write for the small document."""
    data = documents.scan(root)
    if 'code' in data:
        return from_code(data)
    if 'converted' in data or data['main'].endswith('.md'):
        latex = from_converted(root, data)
        return with_pages(data, latex) if 'pdf' in data else latex
    if 'pdf' in data:
        return with_pages(data, None if data['main'].endswith('.pdf') else from_latex(root, data))
    return from_latex(root, data)


def printed_numbers():
    """{printed number: item of the inventory} of the small document."""
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        root = new(Path(folder) / 'x')
        items = from_latex(root, documents.scan(root))['items']
    return {str(n): item for n, item in enumerate(items, 1)}


def with_pages(data, latex):
    """The inventory of the PDF alone, or places in the PDF added to that of the LaTeX file."""
    pdf, items = data['pdf'], printed_numbers()
    entry = {'path': pdf['path'], 'format': 'pdf', 'main': latex is None, 'status': 'complete',
             'sha256': pdf['sha256'], 'pages': len(pdf['pages']),
             'scanned_pages': [p['page'] for p in pdf['pages'] if p['scanned']],
             'pages_read': [p['page'] for p in pdf['pages']]}
    places = {n: {'document': pdf['path'], 'format': 'pdf', 'page': p['page'], 'equation_number': n}
              for p in pdf['pages'] for n in p['equation_numbers']}
    if latex is None:
        found = [{**items[n], 'locations': [place], 'confidence': 'medium'} for n, place in places.items()]
        return {'schema_version': '1.0', 'documents': [entry], 'items': found, 'differences': []}
    known = {i['id']: i for i in latex['items']}
    for n, place in places.items():
        known[items[n]['id']]['locations'].append(place)
    latex['documents'].append(entry)
    return latex


def from_latex(root, data):
    named = {}
    for e in read_spec()['equations']:
        for place in e['provenance'].get('locations', []):
            named.setdefault(place['line_start'], e['id'].replace('.', '_'))
    items = []
    for number, e in enumerate(data['equations'], 1):
        items.append({'id': named.get(e['line_start']) or f'equation_{number}', 'type': 'equation',
                      'content': e['content'], 'confidence': 'low' if e['damaged'] else 'high',
                      'locations': [{'document': data['main'], 'format': 'latex', 'file': e['file'],
                                     'line_start': e['line_start'], 'line_end': e['line_end']}]})
    for number, t in enumerate(data['instruction_like_text'], 1):
        items.append({'id': f'instruction_{number}', 'type': 'instruction_like_text',
                      'content': t['text'], 'confidence': 'high',
                      'locations': [{'document': data['main'], 'format': 'latex', 'file': t['file'],
                                     'line_start': t['line_start']}]})
    return {'schema_version': '1.0', 'documents': [{
        'path': data['main'], 'format': 'latex', 'main': True, 'status': 'complete',
        'sha256': digest((Path(root) / data['main']).read_bytes()),
        'included_files': data['included_files'], 'macros': data['macros']}],
        'items': items, 'differences': []}


def from_converted(root, data):
    """The inventory of a Markdown, Word or ODT file: the user's file is the document."""
    found, items = from_latex(root, data), printed_numbers()
    facts = data.get('converted') or {'format': 'markdown', 'source_sha256': data['read_files'][data['main']]}
    equations = [i for i in found['items'] if i['type'] == 'equation']
    for number, item in enumerate(equations, 1):
        item['id'] = items[str(number)]['id']
    for item in found['items']:
        for place in item['locations']:
            place['format'] = facts['format']
    found['documents'][0].update(format=facts['format'], sha256=facts['source_sha256'])
    return found


def from_code(data):
    """One item for each function of the code of an imported model."""
    return {'schema_version': '1.0', 'differences': [], 'documents': [{
        'path': data['main'], 'format': 'code', 'main': True, 'status': 'complete',
        'sha256': data['read_files'][data['main']]}], 'items': [
            {'id': f'function_{n}', 'type': 'definition', 'title': f['name'], 'content': f['name'], 'confidence': 'high',
             'locations': [{'document': data['main'], 'format': 'code', **{k: f[k] for k in (
                 'file', 'line_start', 'line_end')}}]} for n, f in enumerate(data['code']['functions'], 1)]}


def imported(target):
    """The small model as somebody would import it: code, model and scenarios, no specification."""
    root = with_code(target)
    for folder in ('docs', '.ecosimstudio'):
        shutil.rmtree(root / folder)
    return root


def new(target, tex=True, pdf=None, word=None, markdown=False):
    """A project with the document only: LaTeX, or a file of small_model/pdf, /word or /markdown, or two of them."""
    target = Path(target)
    (target / 'docs/source').mkdir(parents=True)
    if tex:
        shutil.copy2(SMALL / TEX, target / TEX)
    if pdf:
        shutil.copy2(SMALL / 'pdf' / pdf, target / 'docs/source/model.pdf')
    if markdown:
        shutil.copy2(SMALL / 'markdown/model.md', target / 'docs/source')
    if word:
        shutil.copy2(SMALL / 'word' / word, target / 'docs/source' / word)
    return target


def with_spec(target, change=None, approve=True):
    """A project with the reference specification, approved."""
    root = new(target)
    data = read_spec()
    if change:
        change(data)
    write_json(root / SPEC, data)
    if approve:
        spec.approve(root, 'Test', spec.content_hash(data))
    return root


def function(source, name):
    """Text of 'Class.function' in a source, with its decorators."""
    node = generate.units(source)[name]
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
    return '\n'.join(source.split('\n')[start:node.end_lineno])


def reference(path, name):
    return function((CODE / path).read_text(encoding='utf-8'), name)


def with_code(target, change=None, replace=None, allow=True):
    """A complete model. ``replace``: {path: (old text, new text)} plants an error."""
    root = with_spec(target, change)
    generate.write_configuration(root)
    generate.write_skeleton(root)
    for file in CODE.rglob('*.py'):
        relative = file.relative_to(CODE).as_posix()
        text = file.read_text(encoding='utf-8')
        for old, now in [(replace or {}).get(relative, ('', ''))]:
            if old:
                assert text.count(old) >= 1, (relative, old)
                text = text.replace(old, now, 1)
        (root / relative).write_text(text, encoding='utf-8')
        guard.after_write(root, 'code-generator', 'Write', {'file_path': str(root / relative)})
    if allow:
        allow_run(root)
    return root


def allow_run(root):
    record_approval(root, 'first_run', validation.imported_modules(root, None), 'Test')




def project_inventory(pdf):
    """The inventory of a file of small_model/pdf."""
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        return inventory(new(Path(folder) / 'x', tex=False, pdf=pdf))
