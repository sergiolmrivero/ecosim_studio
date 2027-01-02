"""Word (.docx) and OpenDocument (.odt) model documents, converted to LaTeX by pandoc.

pandoc is a separate program that the user installs. It passes over some
formulas without a word: those of the old equation editor, and those in
damaged tables. So the formulas of the original are counted here and compared
with the result, and nothing is lost unnoticed.
"""
import io
import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath

from .project import ProjectError, digest, write_text

FORMATS = {'.docx': 'docx', '.odt': 'odt'}
NAMES = {'markdown': 'Markdown', 'docx': 'Word', 'odt': 'ODT', 'latex': 'LaTeX', 'pdf': 'PDF', 'code': 'Code'}
FOLDER = 'docs/extraction/converted'
CONVERTED = f'{FOLDER}/document.tex'
PICTURES = {'.png', '.jpg', '.jpeg', '.svg'}
MINIMUM = (2, 15)  # the first version that can be told to touch no other file
MAX_BYTES, SECONDS = 200 * 1024 * 1024, 120
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
FALLBACK = '{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback'
DRAW = '{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}'
HREF = '{http://www.w3.org/1999/xlink}href'
MATH = '{http://www.w3.org/1998/Math/MathML}'
NUMBER = re.compile(r'[\s.,;:]*(?:\(([A-Za-z]?\.?\d+(?:\.\d+)*[a-z]?)\))?[\s.,;:]*')
WORD_NUMBER = re.compile(r'\\#\s*(?:\(|\\left\()\s*([A-Za-z]?\.?\d+(?:\.\d+)*[a-z]?)\s*(?:\\right\)|\))')


def pandoc():
    """Path of the program, or an explanation of what to do without it."""
    path = shutil.which('pandoc')
    if not path:
        raise ProjectError('NO_PANDOC', 'Word and ODT documents are read with the program pandoc, which '
                           'is not installed on this computer. Install it from https://pandoc.org, or '
                           'save the document as a PDF and add that instead')
    text = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=30).stdout
    match = re.match(r'pandoc\S*\s+(\d+)\.(\d+)', text)
    if not match or tuple(map(int, match.groups())) < MINIMUM:
        raise ProjectError('NO_PANDOC', 'The installed pandoc is too old. Install a newer version from '
                           'https://pandoc.org, or save the document as a PDF and add that instead')
    return path


def _archive(path):
    """{name: contents} of the parts that are needed."""
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_BYTES:
                raise ProjectError('TOO_LARGE', 'The contents of the document are larger than 200 MB')
            return {i.filename: archive.read(i) for i in archive.infolist() if not i.is_dir()}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError):
        raise ProjectError('BAD_INPUT', f'{path.name} cannot be opened. Is it protected by a password, or '
                           'damaged?') from None


def _parse(parts, name):
    try:
        return ET.fromstring(parts[name])
    except (KeyError, ET.ParseError):
        raise ProjectError('BAD_INPUT', 'The document is damaged: its text cannot be read') from None


def _facts_docx(parts):
    """Formulas, formulas that are pictures of the old editor, tracked changes."""
    facts = {'formulas': 0, 'old_formulas': [], 'tracked_changes': False}
    last = ['']

    def look(node):
        if node.tag in (FALLBACK, W + 'del', W + 'moveFrom'):
            facts['tracked_changes'] |= node.tag != FALLBACK
            return
        if node.tag == W + 'ins':
            facts['tracked_changes'] = True
        if node.tag == M + 'oMath':
            facts['formulas'] += any((t.text or '').strip() for t in node.iter(M + 't'))
            return
        if node.tag == W + 'object':
            if any((o.get('ProgID') or '').startswith(('Equation', 'MathType')) for o in node.iter()):
                facts['old_formulas'].append(last[0][-80:])
            return
        if node.tag == W + 't':
            last[0] += node.text or ''
        for child in node:
            look(child)
        if node.tag == W + 'p' and last[0]:
            last[0] = last[0].strip() + ' '
    for name in ('word/document.xml', 'word/footnotes.xml', 'word/endnotes.xml'):
        if name in parts or name == 'word/document.xml':
            look(_parse(parts, name))
    return facts


def _facts_odt(parts):
    """The same for ODT, where each formula is a small document of its own."""
    facts = {'formulas': 0, 'old_formulas': [], 'tracked_changes': False}
    for node in _parse(parts, 'content.xml').iter():
        if node.tag.endswith('}tracked-changes'):
            facts['tracked_changes'] = True
        if node.tag != DRAW + 'object':
            continue
        name = (node.get(HREF) or '').removeprefix('./').strip('/') + '/content.xml'
        root = _parse(parts, name) if name in parts else node.find(MATH + 'math')
        if root is not None and root.tag == MATH + 'math':
            facts['formulas'] += any((t.text or '').strip() for t in root.iter()
                                     if not t.tag.endswith('annotation'))
    return facts


def _with_plain_links(parts):
    """The ODT file with links to formulas as LibreOffice writes them.

    pandoc does not follow the links of its own ODT files, which end with a slash.
    """
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            if name == 'content.xml':
                data = re.sub(rb'(<draw:object\b[^>]*?xlink:href=")(?:\./)?([^"#:]*?)/?"', rb'\1./\2"', data)
            archive.writestr(name, data)
    return out.getvalue()


# ----------------------------------------------------------------------
# the document as pandoc has read it
# ----------------------------------------------------------------------

def _text(inlines):
    """Text of simple inline elements, or None if there is something else than text."""
    found = ''
    for i in inlines:
        if i['t'] == 'Str':
            found += i['c']
        elif i['t'] in ('Space', 'SoftBreak', 'LineBreak'):
            found += ' '
        elif i['t'] in ('Span', 'Strong', 'Emph'):
            inner = _text(i['c'][1] if i['t'] == 'Span' else i['c'])
            if inner is None:
                return None
            found += inner
        else:
            return None
    return found


def _math(inlines):
    """All formulas in a list of inline elements, also inside emphasis."""
    found = []
    for i in inlines:
        if i['t'] == 'Math':
            found.append(i)
        elif i['t'] in ('Strong', 'Emph'):
            found += _math(i['c'])
        elif i['t'] in ('Span', 'Link'):
            found += _math(i['c'][1])
    return found


def _alone(inlines):
    """(formulas, printed number) if there is nothing else, otherwise None."""
    formulas = _math(inlines)
    if not formulas:
        return None
    rest = _text([i for i in _flat(inlines) if i['t'] != 'Math'])
    match = None if rest is None else NUMBER.fullmatch(rest)
    return (formulas, match.group(1)) if match else None


def _flat(inlines):
    for i in inlines:
        if i['t'] in ('Strong', 'Emph'):
            yield from _flat(i['c'])
        elif i['t'] == 'Span':
            yield from _flat(i['c'][1])
        else:
            yield i


def _displayed(formulas, number):
    """Paragraphs of displayed formulas; the last has the printed number."""
    found = []
    for n, formula in enumerate(formulas, 1):
        text = formula['c'][1].strip()
        own = WORD_NUMBER.search(text)   # Word's own way: "a = b#(1)"
        if own:
            text = WORD_NUMBER.sub('', text, count=1)
        tag = own.group(1) if own else number if n == len(formulas) else None
        found.append({'t': 'Para', 'c': [{'t': 'Math', 'c': [
            {'t': 'DisplayMath'}, text + (f'\\tag{{{tag}}}' if tag else '')]}]})
    return found


def _rows(table):
    """[[blocks of a cell]] of a table without its header."""
    _, _, _, head, bodies, foot = table['c']
    rows = [*head[1], *(r for b in bodies for r in (*b[2], *b[3])), *foot[1]]
    return [[cell[4] for cell in row[1]] for row in rows]


def _layout(table):
    """Displayed formulas of a table that only places a formula beside its number."""
    found = []
    for row in _rows(table):
        inlines = []
        for cell in row:
            for block in cell:
                if block['t'] not in ('Para', 'Plain'):
                    return None
                inlines += [*block['c'], {'t': 'Space'}]
        alone = _alone(inlines)
        if alone is None or len(alone[0]) != 1:
            return None
        found += _displayed(*alone)
    return found


def _tidy(value, odt, in_table=False):
    """A formula alone in its paragraph is displayed; in an ODT file no other one is."""
    if isinstance(value, dict):
        if value.get('t') == 'Math' and odt:
            value['c'][0] = {'t': 'InlineMath'}
        elif 'c' in value:
            value['c'] = _tidy(value['c'], odt, in_table or value.get('t') == 'Table')
        return value
    if not isinstance(value, list):
        return value
    found = []
    for item in value:
        kind = item.get('t') if isinstance(item, dict) else None
        if kind == 'Para' and not in_table and (alone := _alone(item['c'])):
            found += _displayed(*alone)
        elif kind == 'Table' and (formulas := _layout(item)):
            found += formulas
        else:
            found.append(_tidy(item, odt, in_table))
    return found


def _count(value):
    if isinstance(value, dict):
        return 1 if value.get('t') == 'Math' and value['c'][1].strip() else _count(value.get('c'))
    return sum(map(_count, value)) if isinstance(value, list) else 0


def _run(command, data):
    try:
        done = subprocess.run(command, input=data, capture_output=True, timeout=SECONDS)
    except subprocess.TimeoutExpired:
        raise ProjectError('BAD_INPUT', f'The conversion took more than {SECONDS} seconds. Save the '
                           'document as a PDF and add that instead') from None
    if done.returncode:
        raise ProjectError('BAD_INPUT', 'The document cannot be converted: '
                           + done.stderr.decode('utf-8', 'replace').strip()[:300])
    return done.stdout


def convert(root, path):
    """Write the LaTeX text of a document; returns the facts for scan.json."""
    program, kind = pandoc(), FORMATS[path.suffix.lower()]
    parts = _archive(path)
    facts = (_facts_docx if kind == 'docx' else _facts_odt)(parts)
    with tempfile.TemporaryDirectory() as folder:   # pandoc needs a file for this format
        source = Path(folder) / f'document.{kind}'
        source.write_bytes(_with_plain_links(parts) if kind == 'odt' else path.read_bytes())
        document = json.loads(_run([program, '--sandbox', '-f', kind, '-t', 'json', str(source)], None))
    converted = _count(document['blocks'])
    document['blocks'] = _tidy(document['blocks'], kind == 'odt')
    text = _run([program, '--sandbox', '-f', 'json', '-t', 'latex', '--wrap=preserve'],
                json.dumps(document).encode('utf-8')).decode('utf-8')
    target = Path(root) / FOLDER
    shutil.rmtree(target, ignore_errors=True)   # only this module writes there
    write_text(Path(root) / CONVERTED, text)
    for name, data in parts.items():
        place = PurePosixPath(name.removeprefix('word/'))
        if place.parts[0] in ('media', 'Pictures') and len(place.parts) == 2 and \
                place.suffix.lower() in PICTURES and not place.name.startswith('.'):
            (target / place.parts[0]).mkdir(exist_ok=True)
            (target / place).write_bytes(data)
    return {'path': CONVERTED, 'format': kind, 'source_sha256': digest(path.read_bytes()),
            'sha256': digest(text), 'formulas_in_document': facts['formulas'], 'formulas_converted': converted,
            'old_formulas': facts['old_formulas'], 'tracked_changes': facts['tracked_changes']}


def current(root, path, facts):
    """Does the converted text belong to this document?"""
    text = Path(root) / CONVERTED
    return bool(facts) and text.is_file() and facts.get('source_sha256') == digest(path.read_bytes()) \
        and facts.get('sha256') == digest(text.read_bytes())
