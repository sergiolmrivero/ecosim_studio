"""The user's model document: storing it, finding its parts, checking the inventory.

``scan`` reads LaTeX without compiling it. It finds included files, macros and
displayed equations with their lines; understanding them is the work of the
document reader. Its result is compared with the inventory, so that no
equation is lost unnoticed.
"""
import io
import re
import zipfile
from pathlib import Path

from .project import (INVENTORY, ProjectError, digest, finding, read_json, schema_findings,
                      write_json)

SOURCE = 'docs/source'
SCAN = 'docs/extraction/scan.json'
MAX_BYTES = 100 * 1024 * 1024
TEXT = {'.tex', '.bib', '.bbl', '.sty', '.cls', '.bst'}
IMAGES = {'.png', '.jpg', '.jpeg', '.pdf', '.eps', '.svg'}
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
    folder = Path(root) / SOURCE
    if Path(name).suffix.lower() == '.zip':
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ProjectError('BAD_INPUT', 'The archive cannot be read') from None
        members = [m for m in archive.infolist() if not m.is_dir()
                   and Path(m.filename).suffix.lower() in TEXT | IMAGES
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
        if suffix not in TEXT | IMAGES:
            kind = {'.docx': 'Word', '.odt': 'ODT'}.get(suffix)
            raise ProjectError('UNKNOWN_TYPE', f'{kind} documents cannot be read in this version. '
                               'Please supply the LaTeX file' if kind else
                               f'Files of type {suffix or "unknown"} are not used')
        targets[folder.joinpath(*parts)] = content
    for target, content in targets.items():
        if target.is_file() and target.read_bytes() != content:
            old = Path(root) / '.studio_backups' / 'documents' / digest(target.read_bytes())[7:19]
            old.mkdir(parents=True, exist_ok=True)
            target.replace(old / target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return sorted(t.relative_to(root).as_posix() for t in targets)


def sources(root):
    """{path: hash} of all files of the document."""
    folder = Path(root) / SOURCE
    return {p.relative_to(root).as_posix(): digest(p.read_bytes())
            for p in sorted(folder.rglob('*')) if p.is_file()}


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


def main_file(root):
    files = [p for p in sorted((Path(root) / SOURCE).rglob('*.tex'))
             if re.search(r'\\documentclass\b', _without_comments(_text(p)))]
    if len(files) == 1:
        return files[0]
    if files:
        raise ProjectError('MAIN_FILE', 'Several files could be the main document: '
                           + ', '.join(p.name for p in files) + '. Keep only one model per project')
    if any((Path(root) / SOURCE).rglob('*.pdf')):
        raise ProjectError('MAIN_FILE', 'Only a PDF was supplied. This version reads LaTeX; please '
                           'add the .tex file')
    raise ProjectError('MAIN_FILE', 'No LaTeX document was found. Add the file with \\documentclass')


def _find(base, main, name, suffixes):
    for folder in dict.fromkeys((main.parent, base.parent)):
        for suffix in ('', *suffixes):
            path = (folder / (name + suffix)).resolve()
            if path.is_file() and main.parent.resolve() in (path.parent, *path.parents):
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


def _equations(text, file):
    found = []
    names = '|'.join(DISPLAYED)
    opening = re.compile(rf'\\begin\{{({names})(\*?)\}}|\\\[|(?<!\\)\$\$')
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
        if lost:  # the end is missing: stop before the next equation or empty line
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


def scan(root):
    """Files, macros and displayed equations of the LaTeX document."""
    root = Path(root).resolve()
    main = main_file(root)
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
            found = _find(path, main, name, ('.tex',))
            note(name, found, 'input', 'All text and equations of this file')
            if found:
                read(found)
        for match in re.finditer(r'\\includegraphics\s*(?:\[[^]]*\])?\s*\{([^}]+)\}', text):
            note(match.group(1), _find(path, main, match.group(1),
                                       ('.pdf', '.png', '.jpg', '.jpeg', '.eps')),
                 'figure', 'The figure; its caption can still be read')
        for match in re.finditer(r'\\(?:bibliography|addbibresource)\s*\{([^}]+)\}', text):
            for name in match.group(1).split(','):
                note(name.strip(), _find(path, main, name.strip(), ('.bib', '.bbl')),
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
    data = scan(root)
    write_json(Path(root) / SCAN, data)
    return data


def file_findings(data):
    """IN-01 to IN-04 and IN-08, from a scan."""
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
    for t in data['instruction_like_text']:
        findings.append(finding('IN-08', 'warning', f'{t["file"]}, line {t["line_start"]}, contains '
                                f'text that looks like an instruction to a computer: "{t["text"]}". '
                                'It is treated as text and not followed'))
    return findings


def check_inventory(root):
    """All intake checks: schema, coverage of the document, confidence, locations."""
    root = Path(root)
    data = scan(root)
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
    located = []
    for item in inventory['items']:
        for place in item['locations']:
            if place['format'] == 'pdf':
                continue
            path = (root / place['file']).resolve()
            last = place.get('line_end', place['line_start'])
            if (root / SOURCE).resolve() not in path.parents or not path.is_file() or \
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
        if not any(i['type'] == 'instruction_like_text' and f == t['file']
                   and a <= t['line_start'] <= b for f, a, b, i in located):
            findings.append(finding('IN-08', 'blocking', f'The text in {t["file"]}, line '
                                    f'{t["line_start"]}, that looks like an instruction must be '
                                    'listed as instruction_like_text'))
    known = {f['path']: f['found'] for d in inventory['documents']
             for f in d.get('included_files', [])}
    for file in data['included_files']:
        if known.get(file['path']) != file['found']:
            findings.append(finding('IN-01', 'blocking', f'The inventory does not say correctly '
                                    f'whether the file "{file["path"]}" was found'))
    return findings
