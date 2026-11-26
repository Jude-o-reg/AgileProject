# MTU Student Hub — Arduino BLE Noise & CO2 Sensor Backend

Combines the Arduino BLE advertisement beacon (`UNO-Q-Beacon`), resilient BLE receiver (`BT_receiver.py`), SQLite persistence (`database.py`), and FastAPI REST service (`main.py`) under a deterministic ordered boot orchestrator (`boot.py`).

## Architecture & Boot Sequence

Running `python boot.py` (or `python main.py`) boots all system stages in strict sequential order and shuts them down in reverse order on `Ctrl+C`:

1. **Stage 1 — SQLite Database (`database.py`)**: Initializes `sensor_data.db`, enables `WAL` mode + busy timeouts for safe concurrent reader/writer access, migrates legacy `binary_noise_readings` tables to include `co2_ppm`, and verifies read/write readiness.
2. **Stage 2 — FastAPI Server (`main.py`)**: Starts the Uvicorn HTTP server and verifies `GET /health` returns `200 OK` before starting BLE scanning.
3. **Stage 3 — Arduino BLE Receiver (`BT_receiver.py`)**: Starts `BleakScanner` listening for `UNO-Q-Beacon` (`0xFFFF` manufacturer data: 1-byte binary `loud` + 2-byte unsigned little-endian `co2_ppm`). Operates cleanly in standby/retry mode when the Arduino is unplugged or host Bluetooth is disabled.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Running the System

Start all components in order (runs continuously until `Ctrl+C`):

```powershell
.\.venv\Scripts\python.exe boot.py
```

Verify the full 3-stage boot sequence and clean shutdown (even with Arduino disconnected):

```powershell
.\.venv\Scripts\python.exe boot.py --verify-boot
```

### Optional Environment Variables
- `ARDUINO_BLE_NAME`: Expected BLE local name (default: `UNO-Q-Beacon`)
- `ARDUINO_LOCATION`: Room/zone label stored for Arduino readings (default: `UNO-Q-Beacon`)
- `MIN_RECORD_INTERVAL_SECONDS`: Minimum interval between stored BLE packets per device (default: `0.8`)
- `SENSOR_DB_PATH`: Custom path to SQLite database (default: `./sensor_data.db`)
- `API_HOST` / `API_PORT`: FastAPI bind host/port (default: `127.0.0.1` / `8000`)

## API Endpoints

- `GET /` — Service status banner
- `GET /health` — Database health and live Arduino BLE scanner/connection telemetry
- `POST /noise` — Record a reading (`{"noise": 0|1, "co2_ppm": 750, "location": "Library"}`, `co2_ppm` optional)
- `GET /noise` — List all stored sensor readings (newest first)
- `GET /noise/compare/{location}` — Compare the latest two noise states for a location
- `GET /co2` — Summary and list of CO2 readings (`?location=...&limit=100`)

## Running Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
