"""Prepare a model project for work in Claude Code alone.

    ecosimstudio claude-setup <project>

Writes CLAUDE.md, .claude/ (skills, agents, settings) and .mcp.json, after
showing the list. Files that exist with other contents are kept.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .project import HERE, STATE, ProjectError, digest, write_text

PLUGIN = HERE / 'claude'
MINIMUM = (2, 1, 295)  # hooks that refuse when they fail themselves (onFailure)


def _command(*words):
    """Command line for hooks, quoted; the interpreter in use has the application."""
    import shlex
    return shlex.join([sys.executable, '-m', 'ecosim_studio', *words])


def settings():
    hook = {'type': 'command', 'command': _command('hook'), 'timeout': 60}
    return {
        'permissions': {
            'allow': ['mcp__ecosimstudio', f'Read(/{(HERE / "schemas").as_posix()}/**)'],
            'ask': [f'Bash({_command(w)}:*)' for w in ('approve', 'allow', 'decide', 'confirm')]
            + [f'Bash(ecosimstudio {w}:*)' for w in ('approve', 'allow', 'decide', 'confirm')]},
        'hooks': {
            'PreToolUse': [{'matcher': 'Write|Edit|MultiEdit|NotebookEdit|Read|Grep|Glob',
                            'hooks': [{**hook, 'onFailure': 'block'}]}],
            'PostToolUse': [{'matcher': 'Write|Edit', 'hooks': [hook]}],
            'SubagentStop': [{'hooks': [hook]}]}}


def files():
    """{path in the project: contents}."""
    found = {p.relative_to(PLUGIN).as_posix(): p.read_text(encoding='utf-8')
             for folder in ('skills', 'agents') for p in sorted((PLUGIN / folder).rglob('*.md'))}
    found = {f'.claude/{k}': v for k, v in found.items()}
    found['.claude/settings.json'] = json.dumps(settings(), indent=2) + '\n'
    found['.mcp.json'] = json.dumps({'mcpServers': {'ecosimstudio': {
        'command': sys.executable, 'args': ['-m', 'ecosim_studio', 'mcp', '.']}}}, indent=2) + '\n'
    text = (PLUGIN / 'project-CLAUDE.md').read_text(encoding='utf-8')
    found['CLAUDE.md'] = text.replace('{command}', _command())
    return found


def claude_version():
    """(2, 1, 300), or None if Claude Code is not installed."""
    program = shutil.which('claude')
    if not program:
        return None
    try:
        text = subprocess.run([program, '--version'], capture_output=True, text=True,
                              timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r'(\d+)\.(\d+)\.(\d+)', text)
    return tuple(map(int, match.groups())) if match else None


def setup(root, write=False, replace=False):
    """(new files, files with other contents). Writes the new ones if ``write``."""
    root = Path(root)
    if not root.is_dir():
        raise ProjectError('PROJECT_INVALID', f'There is no folder {root}')
    new, different = [], []
    for relative, text in files().items():
        path = root / relative
        if not path.is_file():
            new.append(relative)
        elif digest(path.read_bytes()) != digest(text):
            different.append(relative)
            if replace:
                from .project import backup
                backup(root, relative, 'claude')
        else:
            continue
        if write and (relative in new or replace):
            write_text(path, text)
    if write:
        (root / STATE / 'handoff').mkdir(parents=True, exist_ok=True)
        (root / 'docs' / 'source').mkdir(parents=True, exist_ok=True)
    return new, different
