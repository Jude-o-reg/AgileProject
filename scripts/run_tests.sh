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

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARDUINO_FQBN="${ARDUINO_FQBN:-arduino:zephyr:unoq}"
ARDUINO_CORE="${ARDUINO_CORE:-arduino:zephyr}"
TARGET="${1:-all}"

run_python_tests() {
  echo "==> Installing Python dependencies"
  python -m pip install --upgrade pip
  pip install -r "$ROOT/Arduino_Database/requirements.txt"
  pip install -r "$ROOT/Frontend/Navigator/requirements.txt"

  echo "==> Backend / BLE / database tests"
  (cd "$ROOT/Arduino_Database/backend" && python -m unittest test_integration -v)

  echo "==> Navigator tests"
  (cd "$ROOT/Frontend/Navigator" && python -m unittest test_main -v)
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
