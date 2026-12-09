"""Command line entry point of EcoSim Studio.

    ecosim-studio                       # http://127.0.0.1:8765, workspace ./workspace
    ecosim-studio --port 9000 --workspace /path/to/workspace
    ecosim-studio --import path/to/models/Kaldor_Schumpeter   # copy the project
    ecosim-studio --link   path/to/models/Kaldor_Schumpeter   # edit in place

Same as ``python -m ecosim_studio``. Use the Python interpreter of the
environment where EcoSimpy is installed.
"""
import argparse
import webbrowser
from pathlib import Path

from . import __version__
from .projects import StudioError, Workspace
from .server import serve


def main(argv=None, default_workspace=None):
    parser = argparse.ArgumentParser(prog='ecosim-studio', description='EcoSim Studio')
    parser.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--workspace', default=str(default_workspace or Path.cwd() / 'workspace'),
                        help='folder of projects and executions (default: ./workspace)')
    parser.add_argument('--import', dest='import_path', metavar='DIR',
                        help='copy an EcoSimpy project to the workspace')
    parser.add_argument('--link', dest='link_path', metavar='DIR',
                        help='register an existing EcoSimpy project for in-place editing')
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
    main()
