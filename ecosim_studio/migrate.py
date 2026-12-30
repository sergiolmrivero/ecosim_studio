"""Conversion of projects written for EcoSimpy, the former name of ABMEcoSim.

The two frameworks have the same classes and functions; only the name of the
package changed. scan() lists what has to change in a project, plan() adds the
differences to show, apply() writes the new files after copying the originals
to ``.studio_backups/<date>_migration/files/`` and restore() brings them back.

What is found in the files of a project:

    import EcoSimpy, from EcoSimpy... import x, EcoSimpy.name
        Python code: converted, always in all files.
    the name in comments, docstrings, texts and notebooks
        a mention: reported, changed only in the files the user selects.
        Names that are part of a path or an address are left alone.
    importlib.import_module('EcoSimpy'), exec('import EcoSimpy'), a package
    that needs EcoSimpy, a file that Python cannot read
        a blocker: reported with file and line, and changed by hand.

Code is located with Python's own parser, never by replacing text, so a name
in a string or in a longer word is not taken for an import. No project code
is executed here; check_imports() imports agents/ and spaces/ in a separate
process.
"""
import argparse
import ast
import datetime as dt
import difflib
import functools
import hashlib
import importlib
import importlib.metadata
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tokenize
import traceback
from pathlib import Path

OLD = 'EcoSimpy'
NEW = 'ABMEcoSim'
BACKUPS = '.studio_backups'
SKIP_DIRS = {'__pycache__', 'runs', 'results', 'analisys', 'node_modules', 'venv',
             'env', 'executions', 'site-packages'}
# copies of generated code: converted, but not used when the model runs
NOT_RUN = 'skeleton'
TEXT_SUFFIXES = {'.md', '.txt', '.rst', '.tex', '.ipynb', '.json', '.toml', '.cfg', '.ini',
                 '.yaml', '.yml', '.sh'}
MAX_BYTES = 5 * 1024 * 1024
# the whole word, not a part of a path or address (/home/x/EcoSimpy/src)
WORD_RE = re.compile(rf'(?<![\w/\\]){OLD}(?!\w|/|\\\\)')
DYNAMIC_CALLS = {'import_module', '__import__', 'find_spec', 'exec', 'eval'}
FOLDER_RE = re.compile(r'^\d{8}_\d{6}_\d{6}_migration$')
CHECK_TIMEOUT = 120


class MigrationError(Exception):
    """A conversion that cannot be done; the message is for the user."""


# ----------------------------------------------------------------------
# reading
# ----------------------------------------------------------------------

def _read(path):
    """(text, encoding) of a file, with its line ends and BOM kept."""
    data = path.read_bytes()
    encoding = 'utf-8'
    if path.suffix == '.py':
        encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    elif data.startswith(b'\xef\xbb\xbf'):
        encoding = 'utf-8-sig'
    return data.decode(encoding), encoding


def _files(root):
    """Python and text files of the project, sorted by relative path."""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')]
        for name in names:
            path = Path(folder) / name
            if name.startswith('.') or path.suffix not in TEXT_SUFFIXES | {'.py'}:
                continue
            if path.is_file() and path.stat().st_size <= MAX_BYTES:
                found.append(path)
    return sorted(found, key=lambda p: p.relative_to(root).as_posix())


def _is_old(module):
    return bool(module) and module.split('.')[0] == OLD


@functools.lru_cache(maxsize=1)
def _dependent_packages():
    """{import name: package} of the installed packages that need EcoSimpy."""
    needs = re.compile(rf'{OLD}(?![\w.-])', re.IGNORECASE)
    found = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata['Name'] or ''
        if name.lower().replace('_', '-') in ('ecosim-studio', OLD.lower()):
            continue
        if any(needs.match(r) and 'extra ==' not in r for r in dist.requires or []):
            tops = (dist.read_text('top_level.txt') or name.replace('-', '_')).split()
            found.update({top: name for top in tops})
    return found


def _scan_python(text):
    """(edits, mentions, blockers) of a Python source.

    edits and mentions are character positions of the old name; blockers are
    (line, reason).
    """
    lines = re.split(r'(?<=\n)|(?<=\r)(?!\n)', text)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))

    def position(lineno, col):  # ast columns count utf-8 bytes
        return starts[lineno - 1] + len(lines[lineno - 1].encode('utf-8')[:col].decode('utf-8'))

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as error:
        if re.search(rf'\b(import|from)\s+{OLD}\b', text):
            return [], [], [(getattr(error, 'lineno', None) or 1,
                             f'Python cannot read this file ({error.args[0]}); correct it first')]
        return [], [m.start() for m in WORD_RE.finditer(text)], []

    edits, blockers, reserved, plain = [], [], [], False
    dependents = _dependent_packages()
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
            for alias in node.names:
                if _is_old(alias.name):
                    edits.append(position(alias.lineno, alias.col_offset))
                    plain = plain or alias.asname is None
        elif isinstance(node, ast.ImportFrom) and not node.level:
            modules = [node.module]
            if _is_old(node.module):
                start = position(node.lineno, node.col_offset)
                edits.append(text.index(OLD, start + len('from')))
        elif isinstance(node, ast.Call):
            called = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
            if called in DYNAMIC_CALLS:
                strings = [c for a in [*node.args, *(k.value for k in node.keywords)]
                           for c in ast.walk(a)
                           if isinstance(c, ast.Constant) and isinstance(c.value, str)
                           and OLD in c.value]
                if strings:
                    blockers.append((node.lineno, f'{OLD} is imported from a text in {called}(...); '
                                                  f'write {NEW} there by hand'))
                    reserved += [(position(c.lineno, c.col_offset),
                                  position(c.end_lineno, c.end_col_offset)) for c in strings]
        for module in modules:
            package = dependents.get((module or '').split('.')[0])
            if package:
                blockers.append((node.lineno, f'the package {package} needs {OLD}; '
                                              f'use a version of it for {NEW}'))
    if plain:
        edits += [position(n.lineno, n.col_offset) for n in ast.walk(tree)
                  if isinstance(n, ast.Name) and n.id == OLD]
    names = set()  # the word as a name in code: never a mention
    for token in tokenize.generate_tokens(io.StringIO(text, newline='').readline):
        if token.type == tokenize.NAME and token.string == OLD:
            names.add(starts[token.start[0] - 1] + token.start[1])
    mentions = [m.start() for m in WORD_RE.finditer(text)
                if m.start() not in names and not any(a <= m.start() < b for a, b in reserved)]
    return sorted(set(edits)), mentions, sorted(set(blockers))


def _replace(text, positions):
    for start in sorted(positions, reverse=True):
        assert text.startswith(OLD, start)
        text = text[:start] + NEW + text[start + len(OLD):]
    return text


def _lines(text, positions):
    all_lines = text.split('\n')
    numbers = sorted({text.count('\n', 0, p) + 1 for p in positions})
    return [{'line': n, 'text': all_lines[n - 1].strip()[:200]} for n in numbers]


# ----------------------------------------------------------------------
# what has to change
# ----------------------------------------------------------------------

def _scan(root):
    root = Path(root)
    entries, blockers = [], []
    for path in _files(root):
        relative = path.relative_to(root).as_posix()
        is_code = path.suffix == '.py'
        if OLD.encode() not in path.read_bytes() and not (is_code and _dependent_packages()):
            continue
        try:
            text, encoding = _read(path)
        except (UnicodeDecodeError, SyntaxError):
            if is_code:
                blockers.append({'path': relative, 'line': 1,
                                 'reason': 'the encoding of this file is not declared or is wrong'})
            continue
        edits, mentions, found = (_scan_python(text) if is_code else
                                  ([], [m.start() for m in WORD_RE.finditer(text)], []))
        if path.is_symlink() and (edits or mentions):
            # writing through a link would change a file outside the project
            if edits:
                found.append((1, f'this file is a link to {path.resolve()}; convert that file'))
            edits, mentions = [], []
        blockers += [{'path': relative, 'line': line, 'reason': reason} for line, reason in found]
        if edits or mentions:
            entries.append({'path': relative, 'text': text, 'encoding': encoding,
                            'edits': edits, 'mentions': mentions})
    return entries, blockers


def _runs(path):
    return path.split('/')[0] != NOT_RUN


def run_problem(root):
    """Why the project cannot run yet, or None when it can."""
    entries, blockers = _scan(root)
    blockers = [b for b in blockers if _runs(b['path'])]
    if blockers:
        places = '; '.join(f"{b['path']}, line {b['line']}: {b['reason']}" for b in blockers)
        return f'This project still depends on {OLD}, which was replaced by {NEW}. {places}'
    files = [e['path'] for e in entries if e['edits'] and _runs(e['path'])]
    if files:
        return (f'This project was written for {OLD}, which was replaced by {NEW}. '
                f'Convert it first ({", ".join(files)})')
    return None


def _diff(path, before, after):
    return ''.join(line if line.endswith('\n') else line + '\n' for line in difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f'{path} (now)', tofile=f'{path} (converted)', n=0))


def _token(entries):
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(json.dumps([entry['path'], entry['text']]).encode('utf-8'))
    return digest.hexdigest()


def plan(root):
    """What a conversion would change, for the interface and the command line.

    code      files with imports to convert: path, lines, diff
    mentions  files with the old name in texts: path, lines, diff (of these only)
    blockers  places to change by hand: path, line, reason
    token     identifies this content; apply() refuses another one
    """
    entries, blockers = _scan(root)
    result = {'old': OLD, 'new': NEW, 'code': [], 'mentions': [], 'blockers': blockers,
              'token': _token(entries)}
    for entry in entries:
        for key, group in (('edits', 'code'), ('mentions', 'mentions')):
            if entry[key]:
                after = _replace(entry['text'], entry[key])
                result[group].append({'path': entry['path'],
                                      'lines': _lines(entry['text'], entry[key]),
                                      'diff': _diff(entry['path'], entry['text'], after)})
    result['needed'] = bool(result['code'] or blockers)
    return result


# ----------------------------------------------------------------------
# conversion, check and return to the original
# ----------------------------------------------------------------------

def _write(path, data):
    """Replace a file in one step, keeping its permissions."""
    tmp = path.with_name(f'.{path.name}.tmp')
    tmp.write_bytes(data)
    shutil.copymode(path, tmp)
    os.replace(tmp, path)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def apply(root, token, mentions=()):
    """Convert all code, and the texts of the files in ``mentions``.

    Returns {'converted': paths, 'backup': folder name}. The originals are
    copied before the first file is written; if writing fails, they are put
    back.
    """
    root = Path(root)
    entries, _ = _scan(root)
    if _token(entries) != token:
        raise MigrationError('The files of the project changed since the conversion was shown. '
                             'Open it again to see the current differences')
    unknown = set(mentions) - {e['path'] for e in entries if e['mentions']}
    if unknown:
        raise MigrationError(f'No text to change in: {", ".join(sorted(unknown))}')
    changes = {}
    for entry in entries:
        positions = entry['edits'] + (entry['mentions'] if entry['path'] in mentions else [])
        if positions:
            after = _replace(entry['text'], positions)
            changes[entry['path']] = after.encode(entry['encoding'])
    if not changes:
        raise MigrationError('Nothing to convert')

    name = dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_migration'
    folder = root / BACKUPS / name
    record = {}
    for relative, data in changes.items():
        copy = folder / 'files' / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, copy)
        record[relative] = {'original': _sha(copy.read_bytes()), 'converted': _sha(data)}
    (folder / 'migration.json').write_text(
        json.dumps({'from': OLD, 'to': NEW, 'files': record}, indent=2), encoding='utf-8')
    written = []
    try:
        for relative, data in changes.items():
            written.append(relative)
            _write(root / relative, data)
    except OSError as error:
        for relative in written:
            shutil.copy2(folder / 'files' / relative, root / relative)
        raise MigrationError(f'The files could not be written, and nothing was changed: {error}')
    return {'converted': sorted(changes), 'backup': name}


def restore(root, backup):
    """Put back the originals of a conversion. Refused if a file changed since."""
    root = Path(root)
    folder = root / BACKUPS / str(backup)
    if not FOLDER_RE.match(str(backup)) or not (folder / 'migration.json').is_file():
        raise MigrationError('Conversion backup not found')
    record = json.loads((folder / 'migration.json').read_text(encoding='utf-8'))['files']
    for relative, hashes in record.items():
        path = root / relative
        if not path.is_file() or _sha(path.read_bytes()) != hashes['converted']:
            raise MigrationError(f'{relative} was changed after the conversion. '
                                 f'The originals are in {folder / "files"}')
    for relative in record:
        _write(root / relative, (folder / 'files' / relative).read_bytes())
    return {'restored': sorted(record)}


def check_imports(root):
    """Import agents/ and spaces/ in a separate process; error text or None."""
    from .results import clean_environment  # not above: results needs projects, which needs this module
    command = [sys.executable, '-m', 'ecosim_studio.migrate', '--check', str(Path(root).resolve())]
    try:
        done = subprocess.run(command, cwd=Path(__file__).resolve().parent.parent,
                              env=clean_environment(PYTHONDONTWRITEBYTECODE='1'),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f'Importing agents/ and spaces/ took more than {CHECK_TIMEOUT} s'
    return None if done.returncode == 0 else (done.stderr or done.stdout).strip()[-4000:]


def block_old_framework():
    """Make an import of the old framework fail, even if it is installed.

    Its classes are not those of ABMEcoSim: a model using both would run with
    wrong results instead of an error.
    """
    sys.modules[OLD] = None


def _check(root):
    block_old_framework()
    sys.path.insert(0, str(root))
    for package in ('agents', 'spaces'):
        if (Path(root) / package).is_dir():
            importlib.import_module(package)
            for path in sorted((Path(root) / package).glob('*.py')):
                if path.stem != '__init__':
                    importlib.import_module(f'{package}.{path.stem}')


# ----------------------------------------------------------------------
# command line: ecosimstudio migrate <project>
# ----------------------------------------------------------------------

def command(argv, find_project):
    """find_project(text) gives the folder of a project name or path."""
    parser = argparse.ArgumentParser(
        prog='ecosimstudio migrate',
        description=f'Convert a project written for {OLD} to {NEW}. The originals are kept in '
                    f'{BACKUPS}/.')
    parser.add_argument('project', help='folder of the project, or its name in the workspace')
    parser.add_argument('--workspace', help='folder of projects and executions '
                                            '(default: ./workspace)')
    parser.add_argument('--texts', action='store_true',
                        help='also change the name in comments, texts and notebooks')
    parser.add_argument('--yes', action='store_true', help='convert without asking')
    args = parser.parse_args(argv)

    root = find_project(args.project, args.workspace)
    found = plan(root)
    groups = found['code'] + (found['mentions'] if args.texts else [])
    for item in groups:
        print(item['diff'])
    if found['mentions'] and not args.texts:
        print('The old name also appears in texts (use --texts to change them):')
        for item in found['mentions']:
            print(f"  {item['path']}, line {', '.join(str(x['line']) for x in item['lines'])}")
    for item in found['blockers']:
        print(f"Change by hand: {item['path']}, line {item['line']}: {item['reason']}")
    if not groups:
        print('Nothing to convert.')
        return 1 if found['blockers'] else 0
    if not args.yes:
        try:
            answer = input(f'Convert {root}? The originals are kept in {BACKUPS}/. [y/N] ')
        except EOFError:
            answer = ''
        if answer.strip().lower() not in ('y', 'yes'):
            print('Nothing was changed.')
            return 1
    result = apply(root, found['token'],
                   [m['path'] for m in found['mentions']] if args.texts else [])
    print(f"Converted: {', '.join(result['converted'])}")
    print(f"Originals: {Path(root) / BACKUPS / result['backup'] / 'files'}")
    error = check_imports(root)
    if error:
        print(f'\nThe converted code cannot be imported:\n{error}\n\n'
              'To go back, copy the originals over the converted files.')
        return 1
    if found['blockers']:
        print('The project cannot run until the places listed above are changed by hand.')
        return 1
    print('The converted code was imported without errors.')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--check':
        sys.exit('Use: ecosimstudio migrate <project>')
    try:
        _check(sys.argv[2])
    except BaseException:  # model code may raise anything, even SystemExit
        traceback.print_exc()
        sys.exit(1)
