#!/usr/bin/env bash
# Memory Calendar build helper for Linux.
#
# Usage (from this folder):
#   ./build.sh                # one-folder build
#   ./build.sh --onefile      # single binary
#   ./build.sh --clean        # wipe build/ and dist/ first
#   ./build.sh --venv         # use github/.venv
#   ./build.sh --skip-deps    # assume dependencies are installed
#
# The project itself lives in ../../github. This script never edits sources.
# STATUS: BETA - not verified on real Linux hardware by the maintainer.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../github" && pwd)"

NAME="MemoryCalendar"
ONE_FILE=0
CLEAN=0
SKIP_DEPS=0
USE_VENV=0

while [ $# -gt 0 ]; do
    case "$1" in
        --onefile)   ONE_FILE=1 ;;
        --clean)     CLEAN=1 ;;
        --skip-deps) SKIP_DEPS=1 ;;
        --venv)      USE_VENV=1 ;;
        --name)      shift; NAME="${1:?--name needs a value}" ;;
        -h|--help)
            sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "Unknown argument: $1" >&2; exit 2 ;;
    esac
    shift
done

if [ ! -f "$ROOT/Memory_Calendar.py" ]; then
    echo "Memory_Calendar.py not found in $ROOT" >&2
    exit 1
fi

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "python3 not found. Install Python 3.9+ first." >&2
    exit 1
fi

if [ "$USE_VENV" -eq 1 ]; then
    if [ ! -d "$ROOT/.venv" ]; then
        echo "Creating venv at $ROOT/.venv"
        "$PY" -m venv "$ROOT/.venv"
    fi
    # shellcheck disable=SC1091
    source "$ROOT/.venv/bin/activate"
    PY="python"
fi

echo "Project: $ROOT"
echo "Python : $($PY --version 2>&1)"

if [ "$SKIP_DEPS" -eq 0 ]; then
    echo "Installing dependencies..."
    "$PY" -m pip install --upgrade PySide6 Pillow opencv-python pillow-heif pyinstaller
fi

ARGS=(tools/build_exe.py --name "$NAME")
[ "$ONE_FILE" -eq 1 ] && ARGS+=(--onefile)
[ "$CLEAN" -eq 1 ] && ARGS+=(--clean)

cd "$ROOT"
echo "Running: $PY ${ARGS[*]}"
"$PY" "${ARGS[@]}"

if [ "$ONE_FILE" -eq 1 ]; then
    OUT="$ROOT/dist/$NAME"
else
    OUT="$ROOT/dist/$NAME/$NAME"
fi

if [ -e "$OUT" ]; then
    echo
    echo "Built: $OUT"
    echo "Run with an isolated profile:"
    echo "  TMPHOME=\"\$(mktemp -d)\"; XDG_DATA_HOME=\"\$TMPHOME/.local/share\" \"$OUT\""
else
    echo "Build finished but $OUT was not found. Check the PyInstaller output." >&2
    exit 1
fi
