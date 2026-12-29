#!/usr/bin/env bash
# Starts EcoSimStudio and opens the interface in the default browser.
#
#   ./run_studio.sh                              # http://127.0.0.1:8765
#   ./run_studio.sh --port 9000                  # other options go to run_studio.py
#   ./run_studio.sh --link ../../models/Kaldor_Schumpeter
#   ./run_studio.sh migrate ../../models/Old_Model   # convert to ABMEcoSim
#   PYTHON=/path/venv/bin/python ./run_studio.sh
#
# Ctrl+C stops the server.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

# Python: $PYTHON, otherwise a local venv, otherwise python3 from PATH.
if [[ -z "${PYTHON:-}" ]]; then
    for candidate in "$HERE/.venv/bin/python" "$HERE/../../.venv/bin/python"; do
        if [[ -x "$candidate" ]]; then PYTHON="$candidate"; break; fi
    done
    PYTHON="${PYTHON:-python3}"
fi

if ! "$PYTHON" -c "import ABMEcoSim, numpy, pandas, pyarrow" 2>/dev/null; then
    echo "Error: '$PYTHON' cannot find ABMEcoSim/numpy/pandas/pyarrow." >&2
    echo "Install with: $PYTHON -m pip install -r requirements.txt" >&2
    echo "or set PYTHON=/path/to/venv/bin/python" >&2
    exit 1
fi

# "migrate" converts a project and does not start the server.
if [[ "${1:-}" == "migrate" ]]; then
    exec "$PYTHON" "$HERE/run_studio.py" "$@"
fi

# Reads --host/--port from arguments to build the URL.
HOST="127.0.0.1"
PORT="8765"
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case "${args[i]}" in
        --host) HOST="${args[i+1]:-$HOST}" ;;
        --host=*) HOST="${args[i]#--host=}" ;;
        --port) PORT="${args[i+1]:-$PORT}" ;;
        --port=*) PORT="${args[i]#--port=}" ;;
    esac
done
URL="http://${HOST}:${PORT}"

open_browser() {
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$URL" >/dev/null 2>&1 &
    elif command -v open >/dev/null 2>&1; then
        open "$URL" &
    else
        "$PYTHON" -m webbrowser "$URL" >/dev/null 2>&1 &
    fi
}

# Waits for the server to respond (up to ~15 s) and then opens the browser.
(
    for _ in $(seq 1 60); do
        if "$PYTHON" -c "import urllib.request,sys; urllib.request.urlopen(sys.argv[1], timeout=1)" "$URL" 2>/dev/null; then
            open_browser
            exit 0
        fi
        sleep 0.25
    done
    echo "Warning: server did not respond at $URL; open the address manually." >&2
) &

echo "EcoSimStudio at $URL (Ctrl+C to stop)"
exec "$PYTHON" "$HERE/run_studio.py" "$@"
