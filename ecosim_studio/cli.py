"""Command line entry point of EcoSimStudio.

    ecosim-studio                       # http://127.0.0.1:8765, workspace ./workspace
    ecosim-studio --port 9000 --workspace /path/to/workspace
    ecosim-studio --import path/to/models/Kaldor_Schumpeter   # copy the project
    ecosim-studio --link   path/to/models/Kaldor_Schumpeter   # edit in place
    ecosimstudio migrate path/to/project   # convert to ABMEcoSim (see migrate.py)

Projects made from a model document have more commands: status, stage, check,
run, calibrate, decide, confirm, approve, allow, claude-setup (commands.py).

The commands ``ecosim-studio`` and ``ecosimstudio`` are the same, and the same as
``python -m ecosim_studio``. Use the Python interpreter of the environment where
ABMEcoSim is installed.
"""
import argparse
import sys
import webbrowser
from pathlib import Path

from . import __version__, commands, migrate
from .projects import StudioError, Workspace
from .server import serve


def _find_project(default_workspace):
    """Folder of a project given as a path or as its name in the workspace."""
    def find(text, workspace):
        if Path(text).is_dir():
            return Path(text).resolve()
        root = Path(workspace or default_workspace)
        if not root.is_dir():  # do not create a workspace just to look
            raise StudioError(f'Project not found: {text}')
        return Workspace(root).project(text).path
    return find


def main(argv=None, default_workspace=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    default_workspace = default_workspace or Path.cwd() / 'workspace'
    if argv[:1] == ['migrate']:
        try:
            return migrate.command(argv[1:], _find_project(default_workspace))
        except (StudioError, migrate.MigrationError) as error:
            print(f'Error: {error}', file=sys.stderr)
            return 1
    if argv[:1] and argv[0] in commands.NAMES:
        try:
            return commands.main(argv, _find_project(default_workspace))
        except StudioError as error:
            print(f'Error: {error}', file=sys.stderr)
            return 1

    parser = argparse.ArgumentParser(
        prog='ecosimstudio', description='EcoSimStudio',
        epilog='Other commands: migrate, ' + ', '.join(commands.NAMES[:-2])
        + '. Help: ecosimstudio <command> --help')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--workspace', default=str(default_workspace),
                        help='folder of projects and executions (default: ./workspace)')
    parser.add_argument('--import', dest='import_path', metavar='DIR',
                        help='copy an ABMEcoSim project to the workspace')
    parser.add_argument('--link', dest='link_path', metavar='DIR',
                        help='register an existing ABMEcoSim project for in-place editing')
    parser.add_argument('--name', help='name of the imported/registered project')
    parser.add_argument('--open', action='store_true', help='open the browser')
    args = parser.parse_args(argv)

    workspace = Workspace(args.workspace)
    for path, mode in ((args.import_path, 'copy'), (args.link_path, 'link')):
        if path:
            try:
                project = workspace.import_project(path, args.name, mode)
                print(f'Project {project.name} {"copied" if mode == "copy" else "registered"}: {project.path}')
            except StudioError as error:
                print(f'Warning: {error}')
    if args.open:
        webbrowser.open(f'http://{args.host}:{args.port}')
    serve(args.workspace, args.host, args.port)


if __name__ == '__main__':
    sys.exit(main())
