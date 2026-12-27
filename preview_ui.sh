#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ $# -eq 0 ]]; then
    exec python3 "$SCRIPT_DIR/preview_ui.py"
elif [[ "$1" == "auto" ]]; then
    exec python3 "$SCRIPT_DIR/preview_ui.py" --auto
elif [[ "$1" =~ ^[1-4]$ ]]; then
    exec python3 "$SCRIPT_DIR/preview_ui.py" --variant "$1"
else
    echo "Usage: ./preview_ui.sh [1|2|3|4|auto]"
    exit 1
fi
