"""BLE advertisement receiver for the Arduino noise & CO2 beacon (UNO-Q-Beacon)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import struct
import threading
import time
from typing import Any, Callable

from bleak import BleakScanner
from bleak.exc import BleakError

from database import get_default_db_path, initialize_database, insert_sensor_reading

logger = logging.getLogger("mtu_hub.ble")

COMPANY_ID = 0xFFFF
DEFAULT_ARDUINO_BLE_NAME = "UNO-Q-Beacon"
DEFAULT_MIN_RECORD_INTERVAL_SECONDS = 0.8
DEFAULT_ARDUINO_STALE_SECONDS = 5.0
DEFAULT_RETRY_INTERVAL_SECONDS = 5.0
DEFAULT_STANDBY_LOG_INTERVAL_SECONDS = 30.0
DEFAULT_MONITOR_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True)
class ParsedArduinoPacket:
    """Validated payload unpacked from an Arduino 0xFFFF BLE advertisement."""

    loud: int
    co2_ppm: int
    device_name: str
    device_address: str | None


class ArduinoBLEReceiver:
    """Resilient BLE scanner that ingests Arduino 0xFFFF packets into SQLite."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        db_path_getter: Callable[[], Path] | None = None,
        target_name: str | None = None,
        location: str | None = None,
        min_record_interval: float | None = None,
        stale_timeout: float = DEFAULT_ARDUINO_STALE_SECONDS,
        retry_interval: float = DEFAULT_RETRY_INTERVAL_SECONDS,
        standby_log_interval: float = DEFAULT_STANDBY_LOG_INTERVAL_SECONDS,
        monitor_interval: float = DEFAULT_MONITOR_INTERVAL_SECONDS,
        scanner_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._explicit_db_path = Path(db_path).resolve() if db_path is not None else None
        self._db_path_getter = db_path_getter
        self.target_name = (
            target_name
            if target_name is not None
            else os.environ.get("ARDUINO_BLE_NAME", DEFAULT_ARDUINO_BLE_NAME)
        )
        self._explicit_location = location
        self.min_record_interval = (
            float(min_record_interval)
            if min_record_interval is not None
            else float(
                os.environ.get(
                    "MIN_RECORD_INTERVAL_SECONDS",
                    str(DEFAULT_MIN_RECORD_INTERVAL_SECONDS),
                )
            )
        )
        self.stale_timeout = float(stale_timeout)
        self.retry_interval = float(retry_interval)
        self.standby_log_interval = float(standby_log_interval)
        self.monitor_interval = float(monitor_interval)
        self._scanner_factory = scanner_factory

        self._lock = threading.Lock()
        self._initialized_dbs: set[Path] = set()
        self._known_addresses: set[str] = set()
        self._matched_device_address: str | None = None
        self._last_record_by_device: dict[str, float] = {}

        # Live runtime telemetry exposed to /health and boot logs
        self._scanner_state: str = "stopped"
        self._bluetooth_available: bool | None = None
        self._last_seen_monotonic: float | None = None
        self._last_seen_iso: str | None = None
        self._last_reading: dict[str, Any] | None = None
        self._readings_saved: int = 0
        self._packets_ignored: int = 0
        self._packets_debounced: int = 0
        self._last_error: str | None = None

        # Async lifecycle coordination
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._startup_event: asyncio.Event | None = None
        self._first_packet_event: asyncio.Event | None = None
        self._pending_writes: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def configure(
        self,
        *,
        db_path: Path | str | None = None,
        db_path_getter: Callable[[], Path] | None = None,
        target_name: str | None = None,
        location: str | None = None,
        min_record_interval: float | None = None,
        retry_interval: float | None = None,
        monitor_interval: float | None = None,
        scanner_factory: Callable[..., Any] | None = None,
        reset_state: bool = False,
    ) -> None:
        """Update receiver configuration prior to starting."""
        with self._lock:
            if db_path is not None:
                self._explicit_db_path = Path(db_path).resolve()
            if db_path_getter is not None:
                self._db_path_getter = db_path_getter
            if target_name is not None:
                self.target_name = target_name
            if location is not None:
                self._explicit_location = location
            if min_record_interval is not None:
                self.min_record_interval = float(min_record_interval)
            if retry_interval is not None:
                self.retry_interval = float(retry_interval)
            if monitor_interval is not None:
                self.monitor_interval = float(monitor_interval)
            if scanner_factory is not None:
                self._scanner_factory = scanner_factory
            if reset_state:
                self._explicit_db_path = Path(db_path).resolve() if db_path is not None else None
                self._scanner_factory = scanner_factory
                if retry_interval is None:
                    self.retry_interval = DEFAULT_RETRY_INTERVAL_SECONDS
                if monitor_interval is None:
                    self.monitor_interval = DEFAULT_MONITOR_INTERVAL_SECONDS
                self._initialized_dbs.clear()
                self._known_addresses.clear()
                self._matched_device_address = None
                self._last_record_by_device.clear()
                self._scanner_state = "stopped"
                self._bluetooth_available = None
                self._last_seen_monotonic = None
                self._last_seen_iso = None
                self._last_reading = None
                self._readings_saved = 0
                self._packets_ignored = 0
                self._packets_debounced = 0
                self._last_error = None

    def _resolve_db_path(self) -> Path:
        if self._explicit_db_path is not None:
            return self._explicit_db_path
        if self._db_path_getter is not None:
            return Path(self._db_path_getter()).resolve()
        return get_default_db_path()

    def _resolve_location(self) -> str:
        if self._explicit_location and self._explicit_location.strip():
            return self._explicit_location.strip()
        env_loc = os.environ.get("ARDUINO_LOCATION", "").strip()
        if env_loc:
            return env_loc
        return self.target_name

    def _ensure_db_initialized(self, db_path: Path) -> None:
        """Ensure target SQLite database is initialized without holding self._lock across disk I/O."""
        resolved = db_path.resolve()
        with self._lock:
            needs_init = resolved not in self._initialized_dbs or not resolved.exists()
        if needs_init:
            initialize_database(resolved)
            with self._lock:
                self._initialized_dbs.add(resolved)

    def _notify_first_packet_waiters(self) -> None:
        """Thread-safely signal _first_packet_event, ignoring loop-closed races on shutdown."""
        loop = self._loop
        event = self._first_packet_event
        if loop is not None and event is not None:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass

    def parse_advertisement(
        self, device: Any, advertisement_data: Any
    ) -> ParsedArduinoPacket | None:
        """Validate and unpack an Arduino BLE advertisement packet, or return None."""
        manufacturer_data = getattr(advertisement_data, "manufacturer_data", None)
        if not isinstance(manufacturer_data, dict) or COMPANY_ID not in manufacturer_data:
            return None

        raw_bytes = manufacturer_data[COMPANY_ID]
        if not isinstance(raw_bytes, (bytes, bytearray, memoryview)) or len(raw_bytes) < 3:
            with self._lock:
                self._packets_ignored += 1
            return None

        payload_bytes = bytes(raw_bytes)
        adv_name = getattr(advertisement_data, "local_name", None)
        dev_name = getattr(device, "name", None)
        dev_address = getattr(device, "address", None)
        clean_address = (
            dev_address.strip()
            if isinstance(dev_address, str) and dev_address.strip()
            else None
        )

        adv_clean = adv_name.strip() if isinstance(adv_name, str) and adv_name.strip() else None
        dev_clean = dev_name.strip() if isinstance(dev_name, str) and dev_name.strip() else None
        effective_name = adv_clean or dev_clean

        if effective_name is not None:
            if effective_name != self.target_name:
                with self._lock:
                    self._packets_ignored += 1
                    if clean_address is not None:
                        self._known_addresses.discard(clean_address)
                        if self._matched_device_address == clean_address:
                            self._matched_device_address = None
                return None
            matched_by_name = True
        else:
            matched_by_name = False

        try:
            loud, co2_ppm = struct.unpack("<BH", payload_bytes[:3])
        except struct.error:
            with self._lock:
                self._packets_ignored += 1
            return None

        if loud not in (0, 1):
            with self._lock:
                self._packets_ignored += 1
            return None

        with self._lock:
            known_addr = clean_address is not None and clean_address in self._known_addresses
            if not matched_by_name and not known_addr:
                # Match exact 4-byte advPayload[4] from arduino_noise_sensor.ino (byte 3 is 0x00)
                if len(payload_bytes) != 4 or payload_bytes[3] != 0:
                    self._packets_ignored += 1
                    return None

            if matched_by_name and clean_address is not None:
                self._known_addresses.add(clean_address)
                self._matched_device_address = clean_address
            elif clean_address is not None and self._matched_device_address is None:
                self._matched_device_address = clean_address

        return ParsedArduinoPacket(
            loud=loud,
            co2_ppm=co2_ppm,
            device_name=effective_name or self.target_name,
            device_address=clean_address,
        )

    def _claim_packet_for_storage(
        self, parsed: ParsedArduinoPacket
    ) -> tuple[str, Path, str] | None:
        """Update last-seen state and enforce debounce interval before DB write."""
        now_mono = time.monotonic()
        now_iso = datetime.now(timezone.utc).isoformat()
        device_key = parsed.device_address or parsed.device_name

        with self._lock:
            self._last_seen_monotonic = now_mono
            self._last_seen_iso = now_iso

            last_saved = self._last_record_by_device.get(device_key)
            if (
                self.min_record_interval > 0
                and last_saved is not None
                and (now_mono - last_saved) < self.min_record_interval
            ):
                self._packets_debounced += 1
                claimed = None
            else:
                self._last_record_by_device[device_key] = now_mono
                db_path = self._resolve_db_path()
                location = self._resolve_location()
                claimed = (now_iso, db_path, location)

        self._notify_first_packet_waiters()
        return claimed

    def _persist_packet(
        self,
        parsed: ParsedArduinoPacket,
        recorded_at: str,
        db_path: Path,
        location: str,
    ) -> dict[str, Any] | None:
        """Write a validated, non-debounced Arduino packet to SQLite."""
        try:
            self._ensure_db_initialized(db_path)

            stored = insert_sensor_reading(
                noise=parsed.loud,
                co2_ppm=parsed.co2_ppm,
                location=location,
                timestamp=recorded_at,
                db_path=db_path,
            )
            with self._lock:
                self._readings_saved += 1
                self._last_reading = stored
                self._last_error = None

            logger.info(
                "Saved BLE reading from %s -> Loud: %d (%s), CO2: %d ppm [id=%s]",
                parsed.device_name,
                parsed.loud,
                stored["status"],
                parsed.co2_ppm,
                stored["id"],
            )
            return stored
        except Exception as exc:
            with self._lock:
                self._last_error = f"Database write failed: {exc}"
            logger.error("Failed to store BLE reading in SQLite: %s", exc)
            return None

    def process_advertisement(
        self, device: Any, advertisement_data: Any
    ) -> dict[str, Any] | None:
        """Synchronously validate, debounce, and store an Arduino BLE advertisement."""
        parsed = self.parse_advertisement(device, advertisement_data)
        if parsed is None:
            return None

        claimed = self._claim_packet_for_storage(parsed)
        if claimed is None:
            return None

        recorded_at, db_path, location = claimed
        return self._persist_packet(parsed, recorded_at, db_path, location)

    def _ble_detection_callback(self, device: Any, advertisement_data: Any) -> None:
        """Non-blocking callback invoked by BleakScanner on incoming advertisements."""
        parsed = self.parse_advertisement(device, advertisement_data)
        if parsed is None:
            return

        claimed = self._claim_packet_for_storage(parsed)
        if claimed is None:
            return

        recorded_at, db_path, location = claimed
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._persist_packet(parsed, recorded_at, db_path, location)
            return

        task = loop.create_task(
            asyncio.to_thread(
                self._persist_packet, parsed, recorded_at, db_path, location
            )
        )
        self._pending_writes.add(task)
        task.add_done_callback(self._pending_writes.discard)

    def get_status(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of the BLE receiver and Arduino state."""
        now_mono = time.monotonic()
        with self._lock:
            arduino_connected = (
                self._last_seen_monotonic is not None
                and (now_mono - self._last_seen_monotonic) <= self.stale_timeout
            )
            return {
                "scanner_state": self._scanner_state,
                "scanning": self._scanner_state == "scanning",
                "bluetooth_available": self._bluetooth_available,
                "arduino_connected": arduino_connected,
                "target_device_name": self.target_name,
                "location": self._resolve_location(),
                "matched_device_address": self._matched_device_address,
                "last_seen": self._last_seen_iso,
                "last_reading": self._last_reading,
                "readings_saved": self._readings_saved,
                "packets_ignored": self._packets_ignored,
                "packets_debounced": self._packets_debounced,
                "last_error": self._last_error,
            }

    async def _sleep_or_stop(self, duration: float) -> bool:
        """Sleep up to duration seconds; return True immediately if stop requested."""
        if self._stop_event is None:
            await asyncio.sleep(duration)
            return False
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=duration)
            return True
        except asyncio.TimeoutError:
            return False

    @staticmethod
    def _check_scanner_health(scanner: Any) -> None:
        """Raise BleakError if the underlying OS BLE watcher aborted or stopped mid-run."""
        backend = getattr(scanner, "_backend", None)
        watcher = getattr(backend, "watcher", None)
        watcher_status = getattr(getattr(watcher, "status", None), "name", None)
        if isinstance(watcher_status, str) and watcher_status.upper() in ("ABORTED", "STOPPED"):
            raise BleakError(f"BLE watcher stopped unexpectedly (status={watcher_status})")

    async def _scan_loop(self) -> None:
        """Resilient background BLE scan loop with adapter-error retry and standby logs."""
        assert self._stop_event is not None
        assert self._startup_event is not None

        while not self._stop_event.is_set():
            scanner = None
            scanner_started = False
            try:
                with self._lock:
                    self._scanner_state = "starting"

                factory = self._scanner_factory or BleakScanner
                scanner = factory(detection_callback=self._ble_detection_callback)
                await scanner.start()
                scanner_started = True

                with self._lock:
                    self._scanner_state = "scanning"
                    self._bluetooth_available = True
                    self._last_error = None

                self._startup_event.set()
                logger.info(
                    "BLE scanner active — listening for Arduino '%s' (company ID 0x%04X)",
                    self.target_name,
                    COMPANY_ID,
                )

                last_standby_log = time.monotonic()
                while not self._stop_event.is_set():
                    if await self._sleep_or_stop(self.monitor_interval):
                        break

                    self._check_scanner_health(scanner)

                    now_mono = time.monotonic()
                    status = self.get_status()
                    if (
                        not status["arduino_connected"]
                        and (now_mono - last_standby_log) >= self.standby_log_interval
                    ):
                        logger.info(
                            "Arduino (%s) not detected yet — standing by...",
                            self.target_name,
                        )
                        last_standby_log = now_mono

            except asyncio.CancelledError:
                break
            except (BleakError, OSError, RuntimeError, Exception) as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                with self._lock:
                    self._scanner_state = "bluetooth_unavailable"
                    self._bluetooth_available = False
                    self._last_error = err_msg

                self._startup_event.set()
                logger.warning(
                    "Bluetooth scan unavailable (%s). Arduino receiver standing by; retrying in %.1fs...",
                    err_msg,
                    self.retry_interval,
                )
                if scanner is not None and scanner_started:
                    try:
                        await scanner.stop()
                    except Exception as stop_exc:
                        logger.debug("Ignored error stopping faulted BLE scanner: %s", stop_exc)
                    scanner_started = False

                if await self._sleep_or_stop(self.retry_interval):
                    break
            finally:
                if scanner is not None and scanner_started:
                    try:
                        await scanner.stop()
                    except Exception as stop_exc:
                        logger.debug("Ignored error stopping BLE scanner: %s", stop_exc)

        with self._lock:
            self._scanner_state = "stopped"

    async def start(self, startup_timeout: float = 3.0) -> dict[str, Any]:
        """Start the background BLE receiver task and wait for initial adapter status."""
        if self._task is not None and not self._task.done():
            return self.get_status()

        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._startup_event = asyncio.Event()
        self._first_packet_event = asyncio.Event()
        self._task = asyncio.create_task(self._scan_loop(), name="arduino-ble-receiver")

        try:
            await asyncio.wait_for(self._startup_event.wait(), timeout=startup_timeout)
        except asyncio.TimeoutError:
            logger.warning(
                "BLE scanner initialization still in progress after %.1fs; continuing in background.",
                startup_timeout,
            )

        return self.get_status()

    async def wait_for_arduino(self, timeout: float = 2.0) -> bool:
        """Wait briefly for an initial Arduino packet without failing if disconnected."""
        status = self.get_status()
        if status["arduino_connected"]:
            await self.flush()
            return True
        if status["bluetooth_available"] is False or self._first_packet_event is None:
            return False

        try:
            await asyncio.wait_for(self._first_packet_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return self.get_status()["arduino_connected"]

        await self.flush()
        return self.get_status()["arduino_connected"]

    async def flush(self) -> None:
        """Await any in-flight SQLite insert tasks spawned from BLE callbacks."""
        pending = list(self._pending_writes)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def stop(self) -> None:
        """Cleanly stop BLE scanning and flush pending database writes."""
        if self._stop_event is not None:
            self._stop_event.set()

        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None

        await self.flush()
        with self._lock:
            self._scanner_state = "stopped"
        self._loop = None


# Shared singleton receiver used by main.py, boot.py, and standalone BT_receiver.py
default_receiver = ArduinoBLEReceiver()


def get_ble_receiver() -> ArduinoBLEReceiver:
    """Return the shared ArduinoBLEReceiver singleton."""
    return default_receiver


def advertisement_callback(device: Any, advertisement_data: Any) -> dict[str, Any] | None:
    """Backwards-compatible callback delegating to the shared ArduinoBLEReceiver."""
    return default_receiver.process_advertisement(device, advertisement_data)


async def main() -> None:
    """Standalone entrypoint to initialize SQLite and listen for Arduino BLE packets."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    db_info = initialize_database()
    logger.info("Database ready at %s (journal_mode=%s)", db_info["path"], db_info["journal_mode"])

    status = await default_receiver.start()
    if status["bluetooth_available"] is False:
        logger.warning(
            "Bluetooth adapter unavailable (%s) — receiver will keep retrying.",
            status["last_error"],
        )
    else:
        connected = await default_receiver.wait_for_arduino(timeout=2.0)
        if not connected:
            logger.info(
                "Arduino (%s) not detected yet — standing by for advertisements...",
                default_receiver.target_name,
            )

    try:
        while True:
            await asyncio.sleep(1.0)
    finally:
        await default_receiver.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nScanning stopped.")
