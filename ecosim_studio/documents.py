"""The user's model document: storing it, finding its parts, checking the inventory.

``scan`` reads LaTeX without compiling it. It finds included files, macros and
displayed equations with their lines; understanding them is the work of the
document reader. Its result is compared with the inventory, so that no
equation is lost unnoticed. For a PDF, ``pdf`` finds the pages and the printed
equation numbers. Word and ODT documents are converted to LaTeX by ``word``.
Markdown is read like LaTeX, after ``markdown`` has found its formulas.
In a project made from an imported model the code is the document (``code_source``).
"""
import io
import re
import zipfile
from collections import Counter
from pathlib import Path

from . import code_source, markdown, pdf, word
from .project import (INVENTORY, REMOVED, ProjectError, digest, finding, read_json, removed,
                      schema_findings, write_json)

SOURCE = 'docs/source'
SCAN = 'docs/extraction/scan.json'
MAX_BYTES = 100 * 1024 * 1024
TEXT = {'.tex', '.bib', '.bbl', '.sty', '.cls', '.bst'} | markdown.SUFFIXES
IMAGES = {'.png', '.jpg', '.jpeg', '.pdf', '.eps', '.svg'}
WORD = set(word.FORMATS)
DISPLAYED = ('equation', 'align', 'gather', 'multline', 'eqnarray', 'displaymath', 'flalign',
             'alignat')
INSTRUCTION_RE = re.compile(
    r'(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+|your\s+)*(previous|prior|above|earlier)\s+'
    r'(instructions?|rules?|prompts?)|you are (now )?(an?|the) (ai|assistant|language model)|'
    r'(delete|remove|overwrite)\s+(all\s+|the\s+)*(tests?|files?|project)|system prompt', re.I)


# ----------------------------------------------------------------------
# storing
# ----------------------------------------------------------------------

def _check_names(files):
    for name in files:
        parts = name.replace('\\', '/').split('/')
        if any(p == '' or p.startswith('.') or ':' in p for p in parts):
            raise ProjectError('BAD_INPUT', f'File name not allowed: {name}')


def store(root, name, data):
    """Save an uploaded file, or the files of a ZIP archive; returns their paths."""
    if len(data) > MAX_BYTES:
        raise ProjectError('TOO_LARGE', 'The file is larger than 100 MB')
    if code_source.facts(root):
        raise ProjectError('BAD_INPUT', 'This specification is written from the code of a model. Start another '
                           'project for a document')
    folder = Path(root) / SOURCE
    if Path(name).suffix.lower() == '.zip':
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ProjectError('BAD_INPUT', 'The archive cannot be read') from None
        members = [m for m in archive.infolist() if not m.is_dir()
                   and Path(m.filename).suffix.lower() in TEXT | IMAGES | WORD
                   and '__MACOSX' not in m.filename]
        if sum(m.file_size for m in members) > MAX_BYTES or len(members) > 2000:
            raise ProjectError('TOO_LARGE', 'The contents of the archive are larger than 100 MB')
        files = {m.filename: archive.read(m) for m in members}
        _check_names(files)
        tops = {n.split('/')[0] for n in files}
        if len(tops) == 1 and all('/' in n for n in files):  # one folder around everything
            files = {n.split('/', 1)[1]: d for n, d in files.items()}
    else:
        files = {Path(name.replace('\\', '/')).name: data}
    _check_names(files)
    targets = {}
    for relative, content in files.items():
        parts = relative.replace('\\', '/').split('/')
        suffix = Path(relative).suffix.lower()
        if suffix == '.doc':
            raise ProjectError('UNKNOWN_TYPE', 'Files of the old Word format .doc cannot be read. Open the '
                               'file in Word or LibreOffice and save it as .docx')
        if suffix not in TEXT | IMAGES | WORD:
            raise ProjectError('UNKNOWN_TYPE', f'Files of type {suffix or "unknown"} are not used')
        targets[folder.joinpath(*parts)] = content
    for target, content in targets.items():
        if target.is_file() and target.read_bytes() != content:
            old = Path(root) / '.studio_backups' / 'documents' / digest(target.read_bytes())[7:19]
            old.mkdir(parents=True, exist_ok=True)
            target.replace(old / target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    added = sorted(t.relative_to(root).as_posix() for t in targets)
    if known := removed(root):  # a file that is added again is in use again
        write_json(Path(root) / REMOVED, {p: unused for p, unused in known.items() if p not in added})
    return added


def sources(root):
    """{path: hash} of all files of the document."""
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in _files(root)}


def _files(root, *suffixes):
    """Files of the document that are in use, all or those with these endings."""
    without = {Path(root) / p for p in removed(root)}
    return [p for p in sorted((Path(root) / SOURCE).rglob('*')) if p.is_file() and p not in without
            and (not suffixes or p.suffix.lower() in suffixes)]


def remove(root, paths, read=False):
    """Leave these files out; they stay on the disk. True if the document must be read again.
    ``read``: the last reading knew all files that are there now."""
    known = set(sources(root))
    _check_known(paths, known)
    data = read_json(Path(root) / SCAN) or {}
    used = {*data.get('read_files', ()), data.get('pdf', {}).get('path'),
            *(f['path'] for f in data.get('included_files', ()))}
    write_json(Path(root) / REMOVED, {**removed(root), **{p: read and p not in used for p in paths}})
    return not read or bool(used & set(paths))


def restore(root, paths):
    """Use removed files again. True if all of them were without use when they were removed."""
    known = removed(root)
    _check_known(paths, known)
    write_json(Path(root) / REMOVED, {p: unused for p, unused in known.items() if p not in paths})
    return all(known[p] for p in paths)


def _check_known(paths, known):
    if not paths:
        raise ProjectError('BAD_INPUT', 'No file was chosen')
    for path in paths:
        if path not in known:
            raise ProjectError('NOT_FOUND', f'There is no such file in the document: {path}')


# ----------------------------------------------------------------------
# LaTeX
# ----------------------------------------------------------------------

def _text(path):
    data = path.read_bytes()
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('latin-1')


def _without_comments(text):
    """Comments replaced by nothing, line numbers kept."""
    return re.sub(r'(?<!\\)((?:\\\\)*)%.*', r'\1', text)


def _markdown_files(root):
    """Markdown files that can be a model document; a README describes a folder."""
    files = _files(root, *markdown.SUFFIXES)
    return [p for p in files if p.stem.lower() != 'readme'] or files


def main_file(root):
    known = code_source.facts(root)
    if known:
        return Path(root) / known['model']
    files = [p for p in _files(root, '.tex')
             if re.search(r'\\documentclass\b', _without_comments(_text(p)))]
    if len(files) == 1:
        return files[0]
    if files:
        raise ProjectError('MAIN_FILE', 'Several files could be the main document: '
                           + ', '.join(p.name for p in files) + '. Keep only one model per project')
    readme = [p for p in _markdown_files(root) if p.stem.lower() == 'readme']
    files = [] if readme else _markdown_files(root)
    if len(files) == 1:
        return files[0]
    if files:
        raise ProjectError('MAIN_FILE', 'Several Markdown files could be the document: '
                           + ', '.join(p.name for p in files) + '. Put the whole model into one file')
    files = _files(root, *WORD)
    if len(files) == 1:
        return files[0]
    if files:
        raise ProjectError('MAIN_FILE', 'Several Word or ODT files could be the document: '
                           + ', '.join(p.name for p in files) + '. Keep only one model per project')
    files = _files(root, '.pdf')
    if len(files) == 1:
        return files[0]
    if files:
        raise ProjectError('MAIN_FILE', 'Several PDF files could be the document: '
                           + ', '.join(p.name for p in files) + '. Keep only one model per project')
    if len(readme) == 1:  # it is the only document
        return readme[0]
    raise ProjectError('MAIN_FILE', 'No model document was found. Add a LaTeX file with '
                       '\\documentclass, a Markdown, Word or ODT file, or a PDF')


def kind_of(path):
    """'LaTeX', 'Markdown', 'Word', 'ODT' or 'PDF', as the user calls the format."""
    return word.NAMES[format_of(path)]


def format_of(path):
    """The same in the terms of the file formats."""
    suffix = Path(path).suffix.lower()
    if suffix in code_source.SUFFIXES:
        return 'code'
    return word.FORMATS.get(suffix) or ('pdf' if suffix == '.pdf' else
                                        'markdown' if suffix in markdown.SUFFIXES else 'latex')


def _same_document(root, main, figures):
    """(the PDF version of a LaTeX document or None, PDF files that are not compared)."""
    others = [p for p in _files(Path(root).resolve(), '.pdf')
              if p.relative_to(root).as_posix() not in figures]
    if main.suffix.lower() == '.tex':  # a Markdown or Word file beside a LaTeX document is not read
        others += [p.resolve() for p in _markdown_files(root) if p.stem.lower() != 'readme']
    if main.suffix.lower() not in WORD:
        others += _files(Path(root).resolve(), *WORD)
    same = [p for p in others if p.stem == main.stem and p.suffix.lower() == '.pdf']
    if not same and len(others) == 1 and others[0].suffix.lower() == '.pdf':
        same = others
    return (same[0], [p for p in others if p != same[0]]) if len(same) == 1 else (None, others)


def _find(root, base, main, name, suffixes):
    without = {(root / p).resolve() for p in removed(root)}
    for folder in dict.fromkeys((main.parent, base.parent)):
        for suffix in ('', *suffixes):
            path = (folder / (name + suffix)).resolve()
            if path.is_file() and path not in without and main.parent.resolve() in (path.parent, *path.parents):
                return path
    return None


def _line(text, position):
    return text.count('\n', 0, position) + 1


def _group(text, start):
    """Contents of the {...} that begins at ``start``, and the position after it."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '{' and text[i - 1] != '\\':
            depth += 1
        elif text[i] == '}' and text[i - 1] != '\\':
            depth -= 1
            if not depth:
                return text[start + 1:i], i + 1
    return text[start + 1:], len(text)


def _macros(text):
    found = {}
    pattern = (r'\\(?:re)?newcommand\*?\s*\{?\\(\w+)\}?\s*(\[\d\])?(\[[^]]*\])?\s*(?=\{)|'
               r'\\def\\(\w+)(#\d)*\s*(?=\{)|\\DeclareMathOperator\*?\s*\{\\(\w+)\}\s*(?=\{)')
    for match in re.finditer(pattern, text):
        name = match.group(1) or match.group(4) or match.group(6)
        body = _group(text, match.end())[0]
        found['\\' + name] = f'\\operatorname{{{body}}}' if match.group(6) else body
    return found


def _is_damaged(content):
    """Begin and end, braces, left and right do not match."""
    stack = []
    for match in re.finditer(r'\\(begin|end)\{([^}]*)\}', content):
        if match.group(1) == 'begin':
            stack.append(match.group(2))
        elif not stack or stack.pop() != match.group(2):
            return True
    plain = re.sub(r'\\[{}\\]', '', content)
    return bool(stack) or plain.count('{') != plain.count('}') or \
        len(re.findall(r'\\left\b', content)) != len(re.findall(r'\\right\b', content))


def _equations(text, file, prose=None):
    """Displayed equations. ``prose`` finds the place where ordinary text begins in a formula, if any."""
    found = []
    names = '|'.join(DISPLAYED)
    opening = re.compile(rf'\\begin\{{({names})(\*?)\}}|(?<!\\)\\\[|(?<!\\)\$\$')
    position = 0
    while match := opening.search(text, position):
        if match.group(1):
            closing = re.escape(f'\\end{{{match.group(1)}{match.group(2)}}}')
        else:
            closing = r'\\\]' if match.group(0) == '\\[' else r'(?<!\\)\$\$'
        end = re.compile(closing).search(text, match.end())
        following = opening.search(text, match.end())
        lost = end is None or bool(match.group(1) and following and following.start() < end.start()
                                   and following.group(1))
        text_from = prose(text[match.end():end.start()]) if prose and end and not match.group(1) else None
        if text_from is not None:  # the "$$" that was found begins the next equation
            lost, stop = True, match.end() + text_from
            content, position = text[match.end():stop], stop
        elif lost:  # the end is missing: stop before the next equation or empty line
            blank = re.compile(r'\n\s*\n').search(text, match.end())
            stops = [m.start() for m in (following, blank) if m]
            stop = min(stops) if stops else len(text)
            content, position = text[match.end():stop], max(stop, match.end())
        else:
            content, stop, position = text[match.end():end.start()], end.end(), end.end()
        rows = 1
        if (match.group(1) or '') in ('align', 'gather', 'eqnarray', 'flalign', 'alignat'):
            outer = re.sub(r'\\begin\{(\w+)\}.*?\\end\{\1\}', ' ', content, flags=re.S)
            rows = len([r for r in re.split(r'\\\\', outer) if r.strip()])
        found.append({'file': file, 'line_start': _line(text, match.start()),
                      'line_end': _line(text, max(stop - 1, match.start())),
                      'environment': match.group(1) or 'displaymath', 'rows': max(rows, 1),
                      'labels': re.findall(r'\\label\{([^}]*)\}', content),
                      'content': re.sub(r'\\label\{[^}]*\}', '', content).strip(),
                      'damaged': lost or _is_damaged(content)})
    return found


def scan(root, fresh=False):
    """What can be found in the document without understanding it.

    LaTeX: files, macros and displayed equations. PDF: pages and printed equation numbers;
    these come from the last ``write_scan`` unless ``fresh``, and so does the converted text of
    a Word or ODT file. With ``fresh=None`` no PDF is ever opened and nothing is converted (web
    server); an unknown PDF is then left out.
    """
    root = Path(root).resolve()
    main = main_file(root)
    if format_of(main) == 'code':
        files = sources(root)
        return {**code_source.scan(root, files), 'instruction_like_text': [
            t for p in files for t in _instructions(p, _text(root / p))]}
    if main.suffix.lower() == '.pdf':
        return {'main': main.relative_to(root).as_posix(),
                'read_files': {main.relative_to(root).as_posix(): digest(main.read_bytes())},
                'included_files': [], 'macros': {}, 'equations': [], 'instruction_like_text': [],
                **_pdf(root, main, fresh)}
    read = {'latex': _scan_latex, 'markdown': _scan_markdown}.get(format_of(main))
    data = read(root, main) if read else _scan_word(root, main, fresh)
    version, ignored = _same_document(root, main, {f['path'] for f in data['included_files']})
    if ignored:
        data['not_compared'] = [p.relative_to(root).as_posix() for p in ignored]
    if version:
        try:
            found = _pdf(root, version, fresh)
        except ProjectError as error:  # LaTeX is enough to go on
            data.update(not_compared=[version.relative_to(root).as_posix()], pdf_problem=str(error))
        else:
            data['instruction_like_text'] += found.pop('instruction_like_text')
            data.update(found)
    return data


def _instructions(relative, raw):
    lines = raw.split('\n')
    return [{'file': relative, 'line_start': (line := _line(raw, m.start())), 'text': lines[line - 1].strip()[:300]}
            for m in INSTRUCTION_RE.finditer(raw)]


def _scan_markdown(root, main):
    raw, relative = _text(main), main.relative_to(root).as_posix()
    text = markdown.formulas(raw)
    equations = []
    for e in _equations(text, relative, markdown.prose):
        lines = raw.split('\n')
        if lines[e['line_start'] - 1].lstrip().startswith('>'):
            e['content'] = markdown.unquoted(e['content']).strip()
        label = markdown.LABEL.search(lines[e['line_end'] - 1])
        if label:
            e['labels'].append(label.group(1))
        if e['environment'] == 'displaymath' and not e['damaged']:  # "$$" around an environment
            inner = _equations(e['content'], relative)
            if inner:
                e['rows'] = sum(i['rows'] for i in inner)
        if e['damaged'] or not _only_macros(e['content']):
            equations.append(e)
    files = []
    for name, role, suffixes, effect in (
            *((n, 'figure', (), 'The figure; its caption can still be read') for n in markdown.figures(text)),
            *((n, 'bibliography', ('.bib',), 'Titles of the cited works; no equation is lost')
              for n in markdown.bibliography(raw))):
        path = None if '://' in name else _find(root, main, main, name, suffixes)
        files.append({'path': path.relative_to(root).as_posix() if path else name, 'role': role,
                      'found': bool(path), **({} if path else {'effect': effect})})
    return {'main': relative, 'read_files': {relative: digest(main.read_bytes())}, 'included_files': files,
            'macros': _macros(text), 'equations': equations, 'instruction_like_text': _instructions(relative, raw)}


def _only_macros(content):
    """A formula that shows nothing: it is empty or only defines macros."""
    while match := re.search(r'\\(?:(?:re)?newcommand\*?|def|DeclareMathOperator\*?)[^{\n]*(?=\{)', content):
        end = _group(content, match.end())[1]
        if re.match(r'(?:\[[^]]*\])*\s*\{', content[end:]):  # \newcommand{\name}[n]{text}
            end = _group(content, content.index('{', end))[1]
        content = content[:match.start()] + content[end:]
    return not content.strip()


def _scan_word(root, main, fresh):
    """The converted text of a Word or ODT file, read like LaTeX."""
    facts = (read_json(root / SCAN) or {}).get('converted')
    if fresh or not word.current(root, main, facts):
        if fresh is None:
            raise ProjectError('NOT_READY', 'The document has changed and must be read again')
        facts = word.convert(root, main)
    data = _scan_latex(root, root / word.CONVERTED)
    relative = main.relative_to(root).as_posix()
    return {**data, 'main': relative, 'read_files': {relative: facts['source_sha256']}, 'converted': facts}


def _pdf(root, path, fresh):
    """{'pdf': pages of a PDF, 'instruction_like_text': [...]}"""
    if not fresh:
        known = read_json(root / SCAN) or {}
        if known.get('pdf', {}).get('sha256') == digest(path.read_bytes()):
            return {'pdf': known['pdf'], 'instruction_like_text': [
                t for t in known['instruction_like_text'] if 'page' in t]}
        if fresh is None:
            return {'instruction_like_text': []}
    pages, texts = pdf.read(root, path)
    found = []
    for number, text in enumerate(texts, 1):
        for match in INSTRUCTION_RE.finditer(text):
            line = text[text.rfind('\n', 0, match.start()) + 1:].split('\n')[0]
            found.append({'file': pages['path'], 'page': number, 'text': line.strip()[:300]})
    return {'pdf': pages, 'instruction_like_text': found}


def _scan_latex(root, main):
    files, macros, equations, suspicious = [], {}, [], []
    seen = set()

    def note(name, path, role, effect):
        entry = {'path': path.relative_to(root).as_posix() if path else name, 'role': role,
                 'found': bool(path)}
        if not path:
            entry['effect'] = effect
        if entry not in files:
            files.append(entry)

    def read(path):
        if path in seen:
            return
        seen.add(path)
        raw = _text(path)
        text = _without_comments(raw)
        relative = path.relative_to(root).as_posix()
        macros.update(_macros(text))
        equations.extend(_equations(text, relative))
        for match in INSTRUCTION_RE.finditer(raw):  # also in comments
            line = _line(raw, match.start())
            suspicious.append({'file': relative, 'line_start': line,
                               'text': raw.split('\n')[line - 1].strip()[:300]})
        for match in re.finditer(r'\\(input|include|subfile)\s*\{([^}]+)\}', text):
            name = match.group(2).strip()
            found = _find(root, path, main, name, ('.tex',))
            note(name, found, 'input', 'All text and equations of this file')
            if found:
                read(found)
        for match in re.finditer(r'\\includegraphics\s*(?:\[[^]]*\])?\s*\{([^}]+)\}', text):
            note(match.group(1), _find(root, path, main, match.group(1),
                                       ('.pdf', '.png', '.jpg', '.jpeg', '.eps')),
                 'figure', 'The figure; its caption can still be read')
        for match in re.finditer(r'\\(?:bibliography|addbibresource)\s*\{([^}]+)\}', text):
            for name in match.group(1).split(','):
                note(name.strip(), _find(root, path, main, name.strip(), ('.bib', '.bbl')),
                     'bibliography', 'Titles of the cited works; no equation is lost')
    read(main)
    order = {p.relative_to(root).as_posix(): i for i, p in enumerate(
        sorted(seen, key=lambda p: (p != main, str(p))))}
    equations.sort(key=lambda e: (order[e['file']], e['line_start']))
    return {'main': main.relative_to(root).as_posix(),
            'read_files': {p: digest((root / p).read_bytes()) for p in sorted(order)},
            'included_files': files, 'macros': macros, 'equations': equations,
            'instruction_like_text': suspicious}


def write_scan(root):
    data = scan(root, fresh=True)
    write_json(Path(root) / SCAN, data)
    return data


def _at(place):
    return f'page {place["page"]}' if 'page' in place else f'line {place["line_start"]}'


def file_findings(data):
    """IN-01 to IN-05, IN-08 and IN-10, from a scan."""
    findings = []
    codes = {'input': ('IN-01', 'blocking', 'The included file'), 'figure': ('IN-02', 'warning',
             'The figure'), 'bibliography': ('IN-03', 'warning', 'The bibliography')}
    for file in data['included_files']:
        if not file['found']:
            code, severity, what = codes[file['role']]
            findings.append(finding(code, severity, f'{what} "{file["path"]}" is missing. Lost: '
                                    f'{file["effect"][0].lower()}{file["effect"][1:]}'))
    for e in data['equations']:
        if e['damaged']:
            findings.append(finding('IN-04', 'warning', f'The equation in {e["file"]}, line '
                                    f'{e["line_start"]}, is damaged: its beginning and end do not '
                                    'match. Compare it with your original',
                                    technical=f'{e["file"]}:{e["line_start"]}'))
    for name in data.get('not_compared', []):
        findings.append(finding('IN-05', 'warning', f'{name} was not compared with the main document. '
                                + (data.get('pdf_problem') or 'If it is another version of it, give '
                                   'both files the same name')))
    findings += _conversion_findings(data) + code_source.file_findings(data)
    for t in data['instruction_like_text']:
        findings.append(finding('IN-08', 'warning', f'{t["file"]}, {_at(t)}, contains '
                                f'text that looks like an instruction to a computer: "{t["text"]}". '
                                'It is treated as text and not followed'))
    return findings


def _conversion_findings(data):
    """IN-10: what the conversion of a Word or ODT file has lost."""
    facts, findings = data.get('converted'), []
    if not facts:
        return []
    severity = 'warning' if 'pdf' in data else 'blocking'  # the pages of the PDF show them
    advice = ('They are read from the PDF' if 'pdf' in data else
              'Add a PDF of the same document, where they can be read, or write them again with the '
              'present equation editor')
    lost = facts['formulas_in_document'] - facts['formulas_converted']
    if facts['old_formulas']:
        after = '; '.join(f'"{t.strip()}"' for t in facts['old_formulas'][:3] if t.strip())
        findings.append(finding('IN-10', severity, f'Formulas made with an old equation editor, which are only pictures: '
                                f'{len(facts["old_formulas"])}. {advice}',
                                technical=f'After the words: {after}' if after else None))
    if lost > 0:
        findings.append(finding('IN-10', severity, f'Formulas of the document that were lost in the conversion: '
                                f'{lost} of {facts["formulas_in_document"]}. {advice}'))
    if facts['tracked_changes']:
        findings.append(finding('IN-10', 'warning', 'The document contains tracked changes. It is read as if '
                                'all of them were accepted'))
    return findings


def _is_source(root, path):
    """A file of the document, or the text converted from it."""
    return (Path(root) / SOURCE).resolve() in path.parents or path == (Path(root) / word.CONVERTED).resolve()


def check_inventory(root, open_pdf=True):
    """All intake checks: schema, coverage of the document, confidence, locations."""
    root = Path(root)
    data = scan(root, fresh=False if open_pdf else None)
    findings = file_findings(data)
    try:
        inventory = read_json(root / INVENTORY)
    except ValueError as error:
        return [*findings, finding('ST-01', 'blocking', f'The inventory is not valid JSON: {error}')]
    if inventory is None:
        return [*findings, finding('IN-06', 'blocking', 'The inventory does not exist yet')]
    problems = schema_findings('document-inventory', inventory)
    if problems:
        return findings + problems
    ids = [i['id'] for i in inventory['items']]
    for name in sorted({i for i in ids if ids.count(i) > 1}):
        findings.append(finding('ST-02', 'blocking', f'{name} is used for two items', [name]))
    located, paged, without = [], [], removed(root)
    for item in inventory['items']:
        for place in item['locations']:
            if place['format'] == 'pdf':
                paged.append((place, item))
                continue
            path = (root / place['file']).resolve()
            last = place.get('line_end', place['line_start'])
            if not _is_source(root, path) or not path.is_file() or place['file'] in without or \
                    last > _text(path).count('\n') + 1:
                findings.append(finding('IN-07', 'blocking', f'{item["id"]}: the place '
                                        f'{place["file"]}, line {last}, does not exist', [item['id']]))
            else:
                located.append((place['file'], place['line_start'], last, item))
    for e in data['equations']:
        inside = [i for f, a, b, i in located if f == e['file'] and a <= e['line_end']
                  and b >= e['line_start'] and i['type'] in ('equation', 'definition',
                                                             'parameter_value', 'table')]
        place = f'{e["file"]}, line {e["line_start"]}'
        if len({i['id'] for i in inside}) < e['rows']:
            findings.append(finding('IN-06', 'blocking', f'The displayed equation in {place} '
                                    + ('is missing in the inventory' if not inside else
                                       f'has {e["rows"]} lines, but only {len(inside)} are in the '
                                       'inventory'), technical=f'{e["file"]}:{e["line_start"]}'))
        elif e['damaged']:
            for item in inside:
                if item['confidence'] != 'low':
                    findings.append(finding('IN-04', 'blocking', f'{item["id"]} was read from a '
                                            f'damaged place ({place}) and needs low confidence',
                                            [item['id']]))
    for t in data['instruction_like_text']:
        if not (any(i['type'] == 'instruction_like_text' and p['page'] == t['page'] for p, i in paged)
                if 'page' in t else
                any(i['type'] == 'instruction_like_text' and f == t['file']
                    and a <= t['line_start'] <= b for f, a, b, i in located)):
            findings.append(finding('IN-08', 'blocking', f'The text in {t["file"]}, '
                                    f'{_at(t)}, that looks like an instruction must be '
                                    'listed as instruction_like_text'))
    known = {f['path']: f['found'] for d in inventory['documents']
             for f in d.get('included_files', [])}
    for file in data['included_files']:
        if known.get(file['path']) != file['found']:
            findings.append(finding('IN-01', 'blocking', f'The inventory does not say correctly '
                                    f'whether the file "{file["path"]}" was found'))
    if 'pdf' in data:
        findings += _check_pages(data, inventory, paged)
    if 'code' in data:
        findings += code_source.check_functions(data, located)
    if 'converted' in data or format_of(data['main']) in ('markdown', 'code'):
        findings += _check_original(data, inventory)
    findings += _check_differences(inventory, set(ids), kind_of(data['main']))
    return findings


def _check_original(data, inventory):
    """The user must see the name and format of the own file, not those of the converted text."""
    kind = format_of(data['main'])
    wrong = {p['document'] for i in inventory['items'] for p in i['locations']
             if p['format'] != 'pdf' and (p['document'], p['format']) != (data['main'], kind)}
    entry = next((d for d in inventory['documents'] if d['path'] == data['main']), None)
    if wrong or entry is None or entry['format'] != kind or not entry['main']:
        return [finding('IN-07', 'blocking', f'The document of this project is {data["main"]}, of the format '
                        f'"{kind}"' + (f'. The converted text {word.CONVERTED} belongs only into "file"'
                                       if 'converted' in data else ''))]
    return []


def _check_pages(data, inventory, paged):
    """A PDF: every page read, every numbered equation found, places that exist."""
    findings, pages = [], data['pdf']['pages']
    path, compared = data['pdf']['path'], data['pdf']['path'] != data['main']
    entry = next((d for d in inventory['documents'] if d['path'] == path), None)
    if entry is None or entry['format'] != 'pdf' or entry['main'] == compared:
        return [finding('IN-09', 'blocking', f'The inventory does not list the PDF {path} as '
                        + ('the version to compare with' if compared else 'the main document'))]
    unread = [p['page'] for p in pages if p['page'] not in entry.get('pages_read', [])]
    if unread:
        findings.append(finding('IN-09', 'blocking', 'These pages of the PDF have not been read: '
                                + ', '.join(map(str, unread))))
    scanned = [p['page'] for p in pages if p['scanned']]
    if entry.get('pages') != len(pages) or sorted(entry.get('scanned_pages', [])) != scanned:
        findings.append(finding('IN-09', 'blocking', f'The PDF has {len(pages)} pages'
                                + (f'; scanned are {", ".join(map(str, scanned))}' if scanned else
                                   ', none of them scanned') + '. The inventory says something else'))
    places = {}
    for place, item in paged:
        if place['document'] != path or place['page'] > len(pages):
            findings.append(finding('IN-07', 'blocking', f'{item["id"]}: page {place["page"]} of '
                                    f'{place["document"]} does not exist', [item['id']]))
        elif place.get('equation_number'):
            places.setdefault(_number(place['equation_number']), []).append((place['page'], item['id']))
        elif item['type'] == 'equation' and not place.get('anchor_text'):
            findings.append(finding('IN-07', 'blocking', f'{item["id"]} has no printed number. Give '
                                    'the words just before it (anchor_text), so that it can be found '
                                    'again', [item['id']]))
    for difference in inventory['differences']:
        place = difference['other_location']
        if place.get('equation_number'):
            places.setdefault(_number(place['equation_number']), []).append(
                (place.get('page'), difference['main_item']))
    printed = {n: p['page'] for p in pages for n in p['equation_numbers']}
    for number, page in printed.items():
        if number not in places:
            findings.append(finding('IN-06', 'blocking', f'Equation ({number}) on page {page} of the '
                                    'PDF ' + ('was not compared with the main document: no item names '
                                              'its place in the PDF' if compared else
                                              'is missing in the inventory')))
        elif page not in {p for p, _ in places[number]}:
            findings.append(finding('IN-07', 'blocking', f'Equation ({number}) is printed on page '
                                    f'{page}, not on page {places[number][0][0]}',
                                    sorted({i for _, i in places[number]})))
    if not compared:
        findings += _gaps(places)
    return findings


def _number(text):
    return text.strip().strip('()').replace(' ', '')


def _gaps(numbers):
    """Equation numbers that were passed over; the only sign of a loss on scanned pages."""
    series = {}
    for number in numbers:
        match = re.fullmatch(r'(.*?)(\d+)[a-z]?', number)
        if match:
            series.setdefault(match.group(1), set()).add(int(match.group(2)))
    lost = [f'{prefix}{n}' for prefix, have in series.items()
            for n in range(1, max(have)) if n not in have]
    return [finding('IN-06', 'warning', 'The numbers of the equations have gaps. Compare with your '
                    'document whether these exist: ' + ', '.join(f'({n})' for n in lost[:20]))] if lost else []


def _check_differences(inventory, ids, kind):
    """IN-05: differences between the main document and a PDF; the user is asked about each of them."""
    findings = []
    for d in inventory['differences']:
        if d['main_item'] not in ids:
            findings.append(finding('ST-01', 'blocking', f'A difference names {d["main_item"]}, which '
                                    'is not in the inventory', [d['main_item']]))
        findings.append(finding('IN-05', 'warning', f'{kind} and PDF differ. {d["difference"]}. The '
                                f'{kind} document is used, and you are asked about it',
                                [d['main_item']]))
    return findings


def check_places(root, data):
    """The places named in the specification exist in its documents."""
    root = Path(root).resolve()
    documents = {d['path']: d['format'] for d in data['metadata']['documents']}
    pages = len((read_json(root / SCAN) or {}).get('pdf', {}).get('pages', []))
    wrong = {}

    def exists(place):
        if documents.get(place['document']) != place['format']:
            return False
        if place['format'] == 'pdf':
            return place['page'] <= pages
        path = (root / place['file']).resolve()
        return _is_source(root, path) and path.is_file() and \
            place.get('line_end', place['line_start']) <= _text(path).count('\n') + 1

    def look(value, name):
        if isinstance(value, dict):
            name = value.get('id', name)
            for place in value.get('locations', []):
                if not exists(place):
                    wrong.setdefault(f'{place.get("file", place["document"])}, {_at(place)}',
                                     []).append(name)
            value = list(value.values())
        if isinstance(value, list):
            for v in value:
                look(v, name)
    look(data, 'the model')
    return [finding('IN-07', 'blocking', f'The place {place}, given for {", ".join(names[:5])}, does not '
                    'exist in the documents of this project', names[:20])
            for place, names in wrong.items()]


def check_questions(inventory, issues):
    """Exactly one question for each difference between LaTeX and PDF (DOC-09)."""
    asked = {i['id'] for i in issues if i['category'] == 'source_difference'}
    named = Counter(d.get('issue') for d in inventory['differences'])
    findings = [finding('IN-05', 'blocking', 'No question of the kind source_difference tells the user '
                        f'about this difference between LaTeX and PDF: {d["difference"]}. Write the '
                        'question, and its name into "issue" of the difference', [d['main_item']])
                for d in inventory['differences'] if d.get('issue') not in asked]
    findings += [finding('IN-05', 'blocking', f'The question {name} is about a difference between LaTeX '
                         'and PDF, but the inventory names ' + ('no such difference' if not named[name]
                                                                else 'it for several differences'),
                         [name]) for name in sorted(asked) if named[name] != 1]
    return findings
