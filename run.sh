#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/config.env"

echo "WORK_DIR=$WORK_DIR"
source "$WORK_DIR/obd-env/bin/activate"
cd "$WORK_DIR"
"$WORK_DIR/obd-env/bin/python3" app.py