#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${1:-8080}"
python3 "$DIR/server.py" "$PORT" --no-browser
