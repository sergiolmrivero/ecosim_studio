#!/usr/bin/env python
"""Start EcoSimStudio from the source folder (without installing it).

    python run_studio.py                      # http://127.0.0.1:8765
    python run_studio.py --port 9000 --workspace /path/to/workspace
    python run_studio.py --import ../../models/Kaldor_Schumpeter   # copy the project
    python run_studio.py --link   ../../models/Kaldor_Schumpeter   # edit in place

In VS Code, F5 starts it and opens it in a tab of the editor (.vscode/launch.json).

The workspace defaults to ./workspace next to this file. Once installed with
pip, use the ``ecosim-studio`` command instead (workspace in the current folder).
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ecosim_studio.cli import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main(default_workspace=HERE / 'workspace'))
