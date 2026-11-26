"""Automated integration tests for Arduino BLE ingestion, SQLite persistence, FastAPI endpoints, and ordered boot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import signal
import sqlite3
import struct
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import patch

from bleak.exc import BleakError
from fastapi.testclient import TestClient
import uvicorn

from BT_receiver import ArduinoBLEReceiver, COMPANY_ID
from boot import (
    ManagedUvicornServer,
    _bind_server_socket,
    _format_api_url,
    run_boot_sequence,
)
from database import initialize_database, insert_sensor_reading, verify_database_ready
import main as api_main


@dataclass
class FakeBLEDevice:
    name: str | None = "UNO-Q-Beacon"
    address: str = "AA:BB:CC:DD:EE:01"


@dataclass
class FakeAdvertisementData:
    local_name: str | None = "UNO-Q-Beacon"
    manufacturer_data: dict[int, bytes] = field(default_factory=dict)


def make_arduino_payload(loud: int, co2_ppm: int, unused: int = 0) -> bytes:
    """Pack the exact 4-byte payload emitted by arduino_noise_sensor.ino."""
    return struct.pack("<BHB", loud, co2_ppm, unused)


class TestIntegration(unittest.TestCase):
    """Integration tests for BLE ingestion, SQLite persistence, FastAPI, and ordered boot."""

    def setUp(self) -> None:
        """Save main.DATABASE and create an isolated temporary directory."""
        self._original_db = api_main.DATABASE
        self._temp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._temp_dir.name)

    def tearDown(self) -> None:
        """Restore main.DATABASE, reset shared BLE receiver state, and clean up temp dir."""
        api_main.DATABASE = self._original_db
        api_main.get_ble_receiver().configure(
            db_path=None,
            db_path_getter=api_main._get_active_database,
            reset_state=True,
        )
        self._temp_dir.cleanup()

    def test_legacy_sqlite_migration_adds_co2_column(self) -> None:
        """Existing binary_noise_readings tables without co2_ppm migrate cleanly without data loss."""
        db_file = self.tmp_path / "legacy_sensor.db"
        conn = sqlite3.connect(str(db_file))
        conn.execute(
            """
            CREATE TABLE binary_noise_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                noise INTEGER NOT NULL CHECK (noise IN (0, 1)),
                location TEXT NOT NULL,
                status TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO binary_noise_readings (noise, location, status, timestamp)
            VALUES (1, 'Main Library', 'loud', '2026-11-25T12:00:00+00:00')
            """
        )
        conn.commit()
        conn.close()

        init_info = initialize_database(db_file)
        self.assertTrue(init_info["migrated_co2_column"])
        self.assertEqual(init_info["journal_mode"].lower(), "wal")

        # Re-running initialize_database is idempotent
        second_init = initialize_database(db_file)
        self.assertFalse(second_init["migrated_co2_column"])

        health = verify_database_ready(db_file)
        self.assertTrue(health["healthy"])
        self.assertEqual(health["total_readings"], 1)

    def test_boolean_noise_rejected_by_database_insert(self) -> None:
        """Booleans (True/False) are rejected rather than coerced to 1/0."""
        db_file = self.tmp_path / "bool_guard.db"
        initialize_database(db_file)

        with self.assertRaisesRegex(ValueError, "Invalid noise value"):
            insert_sensor_reading(noise=True, location="Lab", db_path=db_file)  # type: ignore[arg-type]

        with self.assertRaisesRegex(ValueError, "Invalid noise value"):
            insert_sensor_reading(noise=False, location="Lab", db_path=db_file)  # type: ignore[arg-type]

    def test_ble_payload_unpacking_and_sqlite_population(self) -> None:
        """Valid 4-byte 0xFFFF Arduino packets unpack (<BH) and populate SQLite."""
        db_file = self.tmp_path / "ble_ingest.db"
        initialize_database(db_file)

        receiver = ArduinoBLEReceiver(
            db_path=db_file,
            location="Student Hub Zone A",
            min_record_interval=0.0,
        )

        # Named UNO-Q-Beacon packet (quiet, 645 ppm)
        dev = FakeBLEDevice(name="UNO-Q-Beacon", address="11:22:33:44:55:66")
        adv1 = FakeAdvertisementData(
            local_name="UNO-Q-Beacon",
            manufacturer_data={COMPANY_ID: make_arduino_payload(0, 645)},
        )
        stored1 = receiver.process_advertisement(dev, adv1) or {}
        self.assertIsNotNone(stored1)
        self.assertEqual(stored1["noise"], 0)
        self.assertEqual(stored1["co2_ppm"], 645)
        self.assertEqual(stored1["status"], "not loud")
        self.assertEqual(stored1["location"], "Student Hub Zone A")

        # Passive scan packet with no name yet, 4-byte Arduino payload with byte 3 == 0 (loud, 1480 ppm)
        unnamed_dev = FakeBLEDevice(name=None, address="77:88:99:AA:BB:CC")
        adv2 = FakeAdvertisementData(
            local_name=None,
            manufacturer_data={COMPANY_ID: make_arduino_payload(1, 1480, unused=0)},
        )
        stored2 = receiver.process_advertisement(unnamed_dev, adv2) or {}
        self.assertIsNotNone(stored2)
        self.assertEqual(stored2["noise"], 1)
        self.assertEqual(stored2["co2_ppm"], 1480)
        self.assertEqual(stored2["status"], "loud")

        status = receiver.get_status()
        self.assertEqual(status["readings_saved"], 2)
        self.assertTrue(status["arduino_connected"])
        self.assertIsNotNone(status["last_seen"])

    def test_unnamed_nonzero_byte3_rejected_and_wrong_name_evicts_address(self) -> None:
        """Unnamed 0xFFFF packets require byte 3 == 0, and non-matching named packets evict cached address."""
        db_file = self.tmp_path / "ble_address_evict.db"
        initialize_database(db_file)
        receiver = ArduinoBLEReceiver(db_path=db_file, min_record_interval=0.0)

        # 1. Unnamed 4-byte packet with non-zero byte 3 -> rejected
        unnamed_bad = FakeBLEDevice(name=None, address="AA:BB:CC:11:22:33")
        rejected = receiver.process_advertisement(
            unnamed_bad,
            FakeAdvertisementData(
                local_name=None,
                manufacturer_data={COMPANY_ID: make_arduino_payload(1, 700, unused=0x42)},
            ),
        )
        self.assertIsNone(rejected)
        self.assertIsNone(receiver.get_status()["matched_device_address"])

        # 2. Unnamed 4-byte packet with byte 3 == 0 -> provisionally accepted
        accepted = receiver.process_advertisement(
            unnamed_bad,
            FakeAdvertisementData(
                local_name=None,
                manufacturer_data={COMPANY_ID: make_arduino_payload(0, 520, unused=0)},
            ),
        )
        self.assertIsNotNone(accepted)
        self.assertEqual(receiver.get_status()["matched_device_address"], "AA:BB:CC:11:22:33")

        # 3. Scan response reveals the address actually belongs to "OtherDevice" -> evicted!
        named_other = FakeBLEDevice(name="OtherDevice", address="AA:BB:CC:11:22:33")
        evicted = receiver.process_advertisement(
            named_other,
            FakeAdvertisementData(
                local_name="OtherDevice",
                manufacturer_data={COMPANY_ID: make_arduino_payload(1, 900, unused=0)},
            ),
        )
        self.assertIsNone(evicted)
        self.assertIsNone(receiver.get_status()["matched_device_address"])

        # Also verify a previously known address is evicted if it renames away from UNO-Q-Beacon
        known_dev = FakeBLEDevice(name="UNO-Q-Beacon", address="DD:EE:FF:00:11:22")
        self.assertIsNotNone(
            receiver.process_advertisement(
                known_dev,
                FakeAdvertisementData(
                    local_name="UNO-Q-Beacon",
                    manufacturer_data={COMPANY_ID: make_arduino_payload(0, 600)},
                ),
            )
        )
        self.assertEqual(receiver.get_status()["matched_device_address"], "DD:EE:FF:00:11:22")

        renamed_dev = FakeBLEDevice(name="NotArduino", address="DD:EE:FF:00:11:22")
        self.assertIsNone(
            receiver.process_advertisement(
                renamed_dev,
                FakeAdvertisementData(
                    local_name="NotArduino",
                    manufacturer_data={COMPANY_ID: make_arduino_payload(0, 600)},
                ),
            )
        )
        self.assertIsNone(receiver.get_status()["matched_device_address"])

    def test_ble_debounce_prevents_duplicate_rapid_inserts(self) -> None:
        """Rapid duplicate advertisements within min_record_interval are debounced cleanly."""
        db_file = self.tmp_path / "ble_debounce.db"
        initialize_database(db_file)

        receiver = ArduinoBLEReceiver(db_path=db_file, min_record_interval=5.0)
        dev = FakeBLEDevice(name="UNO-Q-Beacon", address="AA:BB:CC:00:11:22")
        adv = FakeAdvertisementData(
            local_name="UNO-Q-Beacon",
            manufacturer_data={COMPANY_ID: make_arduino_payload(1, 910)},
        )

        first = receiver.process_advertisement(dev, adv)
        second = receiver.process_advertisement(dev, adv)

        self.assertIsNotNone(first)
        self.assertIsNone(second)
        status = receiver.get_status()
        self.assertEqual(status["readings_saved"], 1)
        self.assertEqual(status["packets_debounced"], 1)

    def test_malformed_and_unrelated_ble_packets_rejected(self) -> None:
        """Short, malformed, out-of-range, and unrelated named BLE packets are safely ignored."""
        db_file = self.tmp_path / "ble_reject.db"
        initialize_database(db_file)

        receiver = ArduinoBLEReceiver(db_path=db_file, min_record_interval=0.0)
        arduino_dev = FakeBLEDevice(name="UNO-Q-Beacon", address="AA:BB:CC:DD:EE:FF")

        # 1. Unrelated company ID (not 0xFFFF) -> ignored without error
        self.assertIsNone(
            receiver.process_advertisement(
                arduino_dev,
                FakeAdvertisementData(manufacturer_data={0x004C: b"\x01\x02\x03\x04"}),
            )
        )

        # 2. Truncated 0xFFFF payloads (< 3 bytes) -> no struct.error
        for short_payload in (b"", b"\x00", b"\x01\x90"):
            self.assertIsNone(
                receiver.process_advertisement(
                    arduino_dev,
                    FakeAdvertisementData(manufacturer_data={COMPANY_ID: short_payload}),
                )
            )

        # 3. Unrelated named BLE device broadcasting 0xFFFF
        other_dev = FakeBLEDevice(name="SomeOtherGadget", address="DE:AD:BE:EF:00:01")
        self.assertIsNone(
            receiver.process_advertisement(
                other_dev,
                FakeAdvertisementData(
                    local_name="SomeOtherGadget",
                    manufacturer_data={COMPANY_ID: make_arduino_payload(1, 700)},
                ),
            )
        )

        # 4. Invalid loud byte (e.g. 2 instead of 0 or 1)
        self.assertIsNone(
            receiver.process_advertisement(
                arduino_dev,
                FakeAdvertisementData(
                    manufacturer_data={COMPANY_ID: make_arduino_payload(2, 700)}
                ),
            )
        )

        # 5. Unnamed unknown device with non-4-byte 0xFFFF payload
        unknown_dev = FakeBLEDevice(name=None, address="99:99:99:99:99:99")
        self.assertIsNone(
            receiver.process_advertisement(
                unknown_dev,
                FakeAdvertisementData(
                    local_name=None,
                    manufacturer_data={COMPANY_ID: b"\x01\xbc\x02\x00\xff\xff"},
                ),
            )
        )

        status = receiver.get_status()
        self.assertEqual(status["readings_saved"], 0)
        self.assertEqual(status["packets_ignored"], 6)
        self.assertEqual(verify_database_ready(db_file)["total_readings"], 0)

    def test_lazy_db_init_and_fastapi_endpoints(self) -> None:
        """Verify lazy DB creation on endpoint access plus /noise, /co2, /noise/compare, and /health."""
        db_file = self.tmp_path / "lazy_api_test.db"
        with patch.object(api_main, "DATABASE", db_file):
            api_main.get_ble_receiver().configure(db_path=db_file, reset_state=True)

            # Reassigning DATABASE does not touch disk until lifespan or an endpoint runs
            self.assertFalse(db_file.exists())

            with TestClient(api_main.app) as client:
                self.assertTrue(db_file.exists())

                # Root endpoint
                root_resp = client.get("/")
                self.assertEqual(root_resp.status_code, 200)
                self.assertEqual(
                    root_resp.json(), {"message": "MTU Student Hub backend is running"}
                )

                # Health endpoint when BLE scanner has not detected Arduino
                health_resp = client.get("/health")
                self.assertEqual(health_resp.status_code, 200)
                health_data = health_resp.json()
                self.assertEqual(health_data["status"], "ok")
                self.assertTrue(health_data["database"]["healthy"])
                self.assertFalse(health_data["arduino_ble"]["arduino_connected"])

                # Manual POST /noise without co2_ppm (backwards compatibility)
                post1 = client.post("/noise", json={"noise": 0, "location": "Study Room 3"})
                self.assertEqual(post1.status_code, 200)
                post1_data = post1.json()["data"]
                self.assertEqual(post1_data["noise"], 0)
                self.assertIsNone(post1_data["co2_ppm"])
                self.assertEqual(post1_data["status"], "not loud")

                # Compare with only 1 reading -> 404
                cmp_404 = client.get("/noise/compare/Study Room 3")
                self.assertEqual(cmp_404.status_code, 404)

                # POST /noise WITH co2_ppm
                post2 = client.post(
                    "/noise",
                    json={"noise": 1, "co2_ppm": 1250, "location": "Study Room 3"},
                )
                self.assertEqual(post2.status_code, 200)
                post2_data = post2.json()["data"]
                self.assertEqual(post2_data["noise"], 1)
                self.assertEqual(post2_data["co2_ppm"], 1250)
                self.assertEqual(post2_data["status"], "loud")

                # Validation: whitespace-only location -> 422
                bad_loc = client.post("/noise", json={"noise": 0, "location": "   "})
                self.assertEqual(bad_loc.status_code, 422)

                # GET /noise returns both readings newest-first
                all_noise = client.get("/noise")
                self.assertEqual(all_noise.status_code, 200)
                rows = all_noise.json()
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[0]["co2_ppm"], 1250)
                self.assertIsNone(rows[1]["co2_ppm"])

                # GET /noise/compare/{location} (case-insensitive)
                cmp_ok = client.get("/noise/compare/study room 3")
                self.assertEqual(cmp_ok.status_code, 200)
                cmp_body = cmp_ok.json()
                self.assertEqual(cmp_body["change"], "became loud")
                self.assertEqual(cmp_body["previous_noise"], 0)
                self.assertEqual(cmp_body["latest_noise"], 1)

                # GET /co2 returns only non-null CO2 readings with classification
                co2_resp = client.get("/co2")
                self.assertEqual(co2_resp.status_code, 200)
                co2_body = co2_resp.json()
                self.assertEqual(co2_body["count"], 1)
                self.assertEqual(co2_body["latest"]["co2_ppm"], 1250)
                self.assertEqual(co2_body["latest"]["co2_status"], "poor")

    def test_ordered_boot_sequence_with_disconnected_arduino(self) -> None:
        """Boot runs Stage 1 -> Stage 2 -> Stage 3 and reverse shutdown cleanly when Arduino is absent."""

        class IdleScanner:
            def __init__(self, detection_callback: Any = None, **_kwargs: Any) -> None:
                self.callback = detection_callback
                self.started = False

            async def start(self) -> None:
                self.started = True

            async def stop(self) -> None:
                self.started = False

        db_file = self.tmp_path / "boot_idle.db"
        report = asyncio.run(
            run_boot_sequence(
                host="127.0.0.1",
                port=0,
                db_path=db_file,
                verify_only=True,
                arduino_probe_seconds=0.15,
                scanner_factory=IdleScanner,
            )
        )

        self.assertEqual(
            report.events,
            [
                "stage1_db_ready",
                "stage2_api_ready",
                "stage3_ble_ready",
                "shutdown_stage3_ble",
                "shutdown_stage2_api",
                "shutdown_stage1_db",
            ],
        )
        assert report.stage2_health is not None

        self.assertIsNotNone(report.stage2_health)
        self.assertFalse(report.stage2_health["arduino_ble"]["scanning"])

        self.assertIsNotNone(report.final_health)
        assert report.final_health is not None
       
        self.assertTrue(report.final_health["arduino_ble"]["scanning"])
        self.assertTrue(report.final_health["arduino_ble"]["bluetooth_available"])
        self.assertFalse(report.final_health["arduino_ble"]["arduino_connected"])

    def test_ordered_boot_sequence_when_bluetooth_adapter_unavailable(self) -> None:
        """Boot completes cleanly in standby/retry mode when host Bluetooth fails, without calling stop() on unstarted scanner."""
        stop_called_on_unstarted = False

        class DisabledBluetoothScanner:
            def __init__(self, detection_callback: Any = None, **_kwargs: Any) -> None:
                self.callback = detection_callback

            async def start(self) -> None:
                raise BleakError("Bluetooth radio is turned off or not present")

            async def stop(self) -> None:
                nonlocal stop_called_on_unstarted
                stop_called_on_unstarted = True

        db_file = self.tmp_path / "boot_no_bt.db"
        report = asyncio.run(
            run_boot_sequence(
                host="127.0.0.1",
                port=0,
                db_path=db_file,
                verify_only=True,
                arduino_probe_seconds=0.1,
                scanner_factory=DisabledBluetoothScanner,
                retry_interval=0.5,
            )
        )

        self.assertFalse(stop_called_on_unstarted)
        self.assertEqual(
            report.events,
            [
                "stage1_db_ready",
                "stage2_api_ready",
                "stage3_ble_ready",
                "shutdown_stage3_ble",
                "shutdown_stage2_api",
                "shutdown_stage1_db",
            ],
        )
        self.assertIsNotNone(report.final_health)
        assert report.final_health is not None
        ble_info = report.final_health["arduino_ble"]
        self.assertFalse(ble_info["bluetooth_available"])
        self.assertEqual(ble_info["scanner_state"], "bluetooth_unavailable")
        self.assertFalse(ble_info["arduino_connected"])
        self.assertIn("BleakError", ble_info["last_error"] or "")

    def test_mid_runtime_bluetooth_watcher_aborted_updates_health_and_retries(self) -> None:
        """Simulates WinRT watcher transitioning to ABORTED mid-scan and recovering on retry."""
        instances: list[Any] = []

        class AbortableScanner:
            def __init__(self, detection_callback: Any = None, **_kwargs: Any) -> None:
                self.callback = detection_callback
                self.stopped = False
                self.status_obj = SimpleNamespace(name="STARTED")
                self._backend = SimpleNamespace(
                    watcher=SimpleNamespace(status=self.status_obj)
                )
                instances.append(self)

            async def start(self) -> None:
                if len(instances) == 2:
                    # Simulate radio still off on first retry
                    raise BleakError("Radio still disabled")

            async def stop(self) -> None:
                self.stopped = True

        async def _exercise() -> None:
            receiver = ArduinoBLEReceiver(
                db_path=self.tmp_path / "watcher_abort.db",
                monitor_interval=0.04,
                retry_interval=0.08,
                scanner_factory=AbortableScanner,
            )
            try:
                st1 = await receiver.start()
                self.assertTrue(st1["scanning"])
                self.assertTrue(st1["bluetooth_available"])

                # Trigger mid-runtime OS Bluetooth disable (WinRT watcher -> ABORTED)
                instances[0].status_obj.name = "ABORTED"

                # Wait briefly for monitor loop to detect ABORTED and enter retry state
                deadline = asyncio.get_running_loop().time() + 1.0
                saw_unavailable = False
                while asyncio.get_running_loop().time() < deadline:
                    cur = receiver.get_status()
                    if cur["scanner_state"] == "bluetooth_unavailable":
                        saw_unavailable = True
                        self.assertFalse(cur["bluetooth_available"])
                        self.assertFalse(cur["scanning"])
                        break
                    await asyncio.sleep(0.02)

                self.assertTrue(saw_unavailable)
                self.assertTrue(instances[0].stopped)

                # Next retry (instance #3) succeeds and restores scanning=True!
                deadline2 = asyncio.get_running_loop().time() + 1.5
                recovered = False
                while asyncio.get_running_loop().time() < deadline2:
                    cur = receiver.get_status()
                    if len(instances) >= 3 and cur["scanning"] is True:
                        recovered = True
                        self.assertTrue(cur["bluetooth_available"])
                        break
                    await asyncio.sleep(0.02)

                self.assertTrue(recovered)
            finally:
                await receiver.stop()

        asyncio.run(_exercise())

    def test_duplicate_port_bind_fails_in_stage2_before_stage3_scanner(self) -> None:
        """Binding an already-occupied port fails in Stage 2 before Stage 3 BLE scanner starts."""
        self.assertEqual(_format_api_url("0.0.0.0", 8000), "http://127.0.0.1:8000")
        self.assertEqual(_format_api_url("::", 8000), "http://[::1]:8000")
        self.assertEqual(_format_api_url("::1", 8000), "http://[::1]:8000")

        stage3_instantiated = False

        class NeverReachedScanner:
            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                nonlocal stage3_instantiated
                stage3_instantiated = True

        occupied_sock = _bind_server_socket("127.0.0.1", 0)
        occupied_port = int(occupied_sock.getsockname()[1])
        try:
            with self.assertRaises(OSError):
                asyncio.run(
                    run_boot_sequence(
                        host="127.0.0.1",
                        port=occupied_port,
                        db_path=self.tmp_path / "port_conflict.db",
                        verify_only=True,
                        scanner_factory=NeverReachedScanner,
                    )
                )
        finally:
            occupied_sock.close()

        self.assertFalse(stage3_instantiated)

    def test_managed_uvicorn_server_preserves_signal_handlers(self) -> None:
        """ManagedUvicornServer.capture_signals is a no-op so boot.py owns signal shutdown order."""
        sentinel_called = False

        def _custom_sigint_handler(_signum: int, _frame: Any) -> None:
            nonlocal sentinel_called
            sentinel_called = True

        original_handler = signal.getsignal(signal.SIGINT)
        try:
            signal.signal(signal.SIGINT, _custom_sigint_handler)

            srv = ManagedUvicornServer(
                uvicorn.Config(app=api_main.app, host="127.0.0.1", port=0)
            )
            with srv.capture_signals():
                self.assertIs(signal.getsignal(signal.SIGINT), _custom_sigint_handler)

            # Also verify a full non-verify boot cycle preserves boot.py's signal handler while Uvicorn runs
            # and restores _custom_sigint_handler identically on shutdown.
            async def _boot_and_stop() -> None:
                stop_evt = asyncio.Event()
                handler_during_stage3: Any = None

                class QuickIdleScanner:
                    def __init__(self, **_kwargs: Any) -> None:
                        pass

                    async def start(self) -> None:
                        nonlocal handler_during_stage3
                        handler_during_stage3 = signal.getsignal(signal.SIGINT)
                        asyncio.get_running_loop().call_later(0.1, stop_evt.set)

                    async def stop(self) -> None:
                        pass

                report = await run_boot_sequence(
                    host="127.0.0.1",
                    port=0,
                    db_path=self.tmp_path / "sig_test.db",
                    verify_only=False,
                    arduino_probe_seconds=0.05,
                    scanner_factory=QuickIdleScanner,
                    external_stop_event=stop_evt,
                ) or {}
                self.assertTrue(callable(handler_during_stage3))
                self.assertIsNot(handler_during_stage3, _custom_sigint_handler)
                self.assertEqual(
                    report.events,
                    [
                        "stage1_db_ready",
                        "stage2_api_ready",
                        "stage3_ble_ready",
                        "shutdown_stage3_ble",
                        "shutdown_stage2_api",
                        "shutdown_stage1_db",
                    ],
                )

            asyncio.run(_boot_and_stop())
            self.assertIs(signal.getsignal(signal.SIGINT), _custom_sigint_handler)
            self.assertFalse(sentinel_called)
        finally:
            signal.signal(signal.SIGINT, original_handler)

    def test_ordered_boot_streams_simulated_arduino_packets_into_sqlite(self) -> None:
        """When UNO-Q-Beacon broadcasts during Stage 3, readings flow into SQLite via async worker."""

        class BroadcastingScanner:
            def __init__(self, detection_callback: Any = None, **_kwargs: Any) -> None:
                self.callback = detection_callback

            async def start(self) -> None:
                if self.callback is not None:
                    self.callback(
                        FakeBLEDevice(name="UNO-Q-Beacon", address="CA:FE:BA:BE:00:01"),
                        FakeAdvertisementData(
                            local_name="UNO-Q-Beacon",
                            manufacturer_data={COMPANY_ID: make_arduino_payload(1, 780)},
                        ),
                    )

            async def stop(self) -> None:
                return

        db_file = self.tmp_path / "boot_streaming.db"
        report = asyncio.run(
            run_boot_sequence(
                host="127.0.0.1",
                port=0,
                db_path=db_file,
                verify_only=True,
                arduino_probe_seconds=0.5,
                scanner_factory=BroadcastingScanner,
            )
        )

        self.assertIsNotNone(report.final_health)
        assert report.final_health is not None
        self.assertTrue(report.final_health["arduino_ble"]["arduino_connected"])
        self.assertEqual(report.final_health["arduino_ble"]["readings_saved"], 1)
        self.assertEqual(verify_database_ready(db_file)["total_readings"], 1)

    def test_boot_aborts_if_stage1_database_fails(self) -> None:
        """If Stage 1 DB initialization fails, boot aborts immediately before Stage 2 or 3."""
        invalid_db_dir = self.tmp_path / "is_a_directory"
        invalid_db_dir.mkdir()
        stage2_or_3_called = False

        class ShouldNeverStartScanner:
            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                nonlocal stage2_or_3_called
                stage2_or_3_called = True

        with self.assertRaises((sqlite3.OperationalError, OSError, RuntimeError)):
            asyncio.run(
                run_boot_sequence(
                    host="127.0.0.1",
                    port=0,
                    db_path=invalid_db_dir,
                    verify_only=True,
                    scanner_factory=ShouldNeverStartScanner,
                )
            )

        self.assertFalse(stage2_or_3_called)


if __name__ == "__main__":
    unittest.main()
