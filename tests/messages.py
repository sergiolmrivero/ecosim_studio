"""Texts of the Python modules that the browser can show (test helper, used by test_language.py).

Each text is a template: "{}" stands for a value of an f-string. Texts for Claude agents, for the
command line and for generated files are left out.
"""
import ast
import re
from pathlib import Path

from ecosim_studio import projects, workflow

PACKAGE = Path(__file__).resolve().parent.parent / 'ecosim_studio'
MODULES = ('access', 'claude_setup', 'calibration/__init__', 'calibration/steady_state', 'calibration/sweep', 'checks/__init__', 'checks/empirical', 'checks/runs',
           'checks/unit', 'claude_worker', 'code_source', 'corrections', 'documents', 'expressions', 'generate', 'lab', 'markdown', 'migrate', 'pdf', 'phases', 'project', 'projects', 'results', 'revision', 'runner', 'scenario_check', 'server', 'spec', 'tools/__init__', 'trace',
           'validation', 'values', 'word', 'workflow', 'workflow_routes')
# arguments of these calls are not for the user of the browser
OTHER_READERS = {'job', 'repair', 'compile', 'sub', 'match', 'search', 'fullmatch', 'finditer', 'findall', 'print',
                 'add_argument', 'ArgumentParser', 'write_text', 'dedent', 'startswith', 'endswith', 'replace', 'split',
                 'removeprefix', 'encode', 'send_header', 'route', 'loads', 'strftime'}
# parts of generated code and other texts that no user reads in the browser
CODE = re.compile(r'"""|^\s*(def|class|from|import|raise) |charset=|^Place the \{\}|^Paid at each|^Not paid here|'
                  r'^random number, drawn|^Checks after writing|^, (last period|\{\} periods|sum over)|\[y/N\]|'
                  r'^Use: |^Error|'
                  # tasks of Claude agents
                  r'^(Build the inventory|images of the|Write \{\}/|Give this task|Items of this job|Findings of the checks|'
                  r'File formats|At the end write|Check the specification|The specification was checked before|metadata\.doc|'
                  r'No question of the kind|The handover |the version to compare|\. The (document|PDF) |\. Some functions exist|'
                  r'\[left, top|first and last period, c|the main document$|Configuration file for|: still working)')


def _template(node):
    """(text with {} for values, nodes that belong to it) or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, [node]
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in node.values), \
            [node, *(v for v in node.values if isinstance(v, ast.Constant))]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [_template(n) for n in (node.left, node.right)]
        if any(parts):
            return ''.join(p[0] if p else '{}' for p in parts), [node, *(n for p in parts if p for n in p[1])]
    return None


def _short():
    """Texts with one word, which the search below leaves out, and texts of data files."""
    known = {t: 'projects' for d in projects.DISTRIBUTIONS for t in (d['group'], d['label'], d['help'])}
    known.update({m['note']: 'models.json' for m in workflow.MODELS['choices']})
    # Claude agents and groups of work in the progress line
    known.update(dict.fromkeys(('{} starts', 'Finished', 'read', 'review', 'report', 'tests', 'formalize', 'apply', 'request', 'repair',
                                 'equations', 'agents', 'markets', 'Equations', 'Agents', 'Markets', *(
        path.stem.replace('-', ' ').capitalize() for path in (PACKAGE / 'claude/agents').glob('*.md'))), 'workflow'))
    # names of the series in the table of stylized facts
    series = [t for n in ('consumption', 'investment', 'unemployment', 'output') for t in (n, n.capitalize())]
    known.update(dict.fromkeys((*series, 'Inflation', 'Markup', 'Changes of inventories', 'Inventories to sales',
                                'Bank leverage', 'positive', 'negative', 'above 0.5', 'below 1 (paper 0.80)',
                                'above 2 (paper 4.61)', 'above 2 (paper 8.22)'), 'checks/empirical'))
    return known | dict.fromkeys(('{} seconds', '{} minutes'), 'tools/__init__')


def texts():
    found = _short()
    for module in MODULES:
        tree = ast.parse((PACKAGE / f'{module}.py').read_text(encoding='utf-8'))
        done = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (
            ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}

        def look(node):
            if isinstance(node, ast.Call):
                name = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
                if name in OTHER_READERS:
                    look(node.func)
                    return
            known = None if id(node) in done else _template(node)
            if known:
                text, used = known
                text = re.sub(r'\{[a-z_]+\}', '{}', text)  # texts for str.format
                done.update(map(id, used))
                words = re.sub(r'\{\}', ' ', text)
                if re.search(r'[A-Za-z]{2,}[,:;.]? +[A-Za-z(]', words) and not CODE.search(text) \
                        and not re.search(r'^\s*[#<]|\\[a-z(\[]|^[A-Z][A-Za-z-]+/', text):
                    found.setdefault(text, module)
            for child in ast.iter_child_nodes(node):
                look(child)
        look(tree)
    return found


if __name__ == '__main__':
    for text, module in texts().items():
        print(module, text.replace('\n', '\\n'), sep=' | ')
