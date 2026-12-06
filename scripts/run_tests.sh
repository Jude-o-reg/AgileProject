#!/usr/bin/env bash
# Runs all project tests: Python unit tests and the Arduino sketch compile check.
#
# Usage:
#   scripts/run_tests.sh            # run everything
#   scripts/run_tests.sh python     # Python unit tests only
#   scripts/run_tests.sh arduino    # Arduino compile check only
#
# Environment overrides:
#   ARDUINO_FQBN   board to compile for   (default: arduino:zephyr:unoq)
#   ARDUINO_CORE   core to install        (default: arduino:zephyr)
#   SKIP_PIP=1     skip pip install       (useful when local venv is already set up)

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARDUINO_FQBN="${ARDUINO_FQBN:-arduino:zephyr:unoq}"
ARDUINO_CORE="${ARDUINO_CORE:-arduino:zephyr}"
TARGET="${1:-all}"

if [[ -n "${PYTHON_BIN:-}" ]]; then
  :
elif [[ -x "$ROOT/.venv/Scripts/python.exe" ]]; then
  PYTHON_BIN="$ROOT/.venv/Scripts/python.exe"
elif [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
else
  PYTHON_BIN="python"
fi

run_python_tests() {
  if [[ "${SKIP_PIP:-0}" != "1" ]]; then
    echo "==> Installing Python dependencies ($PYTHON_BIN)"
    "$PYTHON_BIN" -m pip install --upgrade pip
    (cd "$ROOT" && "$PYTHON_BIN" -m pip install -r "Arduino_Database/requirements.txt")
    (cd "$ROOT" && "$PYTHON_BIN" -m pip install -r "Frontend/Navigator/requirements.txt")
  fi

  echo "==> Backend / BLE / database tests"
  (cd "$ROOT/Arduino_Database/backend" && "$PYTHON_BIN" -m unittest test_integration -v)

  echo "==> Navigator tests"
  (cd "$ROOT/Frontend/Navigator" && "$PYTHON_BIN" -m unittest test_main -v)
}

run_arduino_tests() {
  if ! command -v arduino-cli >/dev/null 2>&1; then
    echo "arduino-cli is not installed" >&2
    exit 1
  fi

  echo "==> Installing Arduino core and libraries"
  arduino-cli core update-index
  arduino-cli core install "$ARDUINO_CORE"
  arduino-cli lib install ArduinoBLE

  echo "==> Compiling sketch for $ARDUINO_FQBN"
  arduino-cli compile --fqbn "$ARDUINO_FQBN" "$ROOT/Arduino_Database/arduino_noise_sensor"
}

case "$TARGET" in
  python)  run_python_tests ;;
  arduino) run_arduino_tests ;;
  all)     run_python_tests; run_arduino_tests ;;
  *) echo "Usage: $0 [all|python|arduino]" >&2; exit 2 ;;
esac

echo "==> All requested tests passed"
