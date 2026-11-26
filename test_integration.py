"""Automated integration tests for Arduino BLE ingestion, SQLite persistence, FastAPI endpoints, and ordered boot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import signal
import sqlite3
import struct
from types import SimpleNamespace
from typing import Any

from bleak.exc import BleakError
from fastapi.testclient import TestClient
import pytest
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


@pytest.fixture(autouse=True)
def _restore_global_state() -> Any:
    """Restore main.DATABASE and shared BLE receiver state after every test."""
    original_db = api_main.DATABASE
    yield
    api_main.DATABASE = original_db
    api_main.get_ble_receiver().configure(
        db_path=None,
        db_path_getter=api_main._get_active_database,
        reset_state=True,
    )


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


def test_legacy_sqlite_migration_adds_co2_column(tmp_path: Path) -> None:
    """Existing binary_noise_readings tables without co2_ppm migrate cleanly without data loss."""
    db_file = tmp_path / "legacy_sensor.db"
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
    assert init_info["migrated_co2_column"] is True
    assert init_info["journal_mode"].lower() == "wal"

    # Re-running initialize_database is idempotent
    second_init = initialize_database(db_file)
    assert second_init["migrated_co2_column"] is False

    health = verify_database_ready(db_file)
    assert health["healthy"] is True
    assert health["total_readings"] == 1


def test_boolean_noise_rejected_by_database_insert(tmp_path: Path) -> None:
    """Booleans (True/False) are rejected rather than coerced to 1/0."""
    db_file = tmp_path / "bool_guard.db"
    initialize_database(db_file)

    with pytest.raises(ValueError, match="Invalid noise value"):
        insert_sensor_reading(noise=True, location="Lab", db_path=db_file)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Invalid noise value"):
        insert_sensor_reading(noise=False, location="Lab", db_path=db_file)  # type: ignore[arg-type]


def test_ble_payload_unpacking_and_sqlite_population(tmp_path: Path) -> None:
    """Valid 4-byte 0xFFFF Arduino packets unpack (<BH) and populate SQLite."""
    db_file = tmp_path / "ble_ingest.db"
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
    stored1 = receiver.process_advertisement(dev, adv1)
    assert stored1 is not None
    assert stored1["noise"] == 0
    assert stored1["co2_ppm"] == 645
    assert stored1["status"] == "not loud"
    assert stored1["location"] == "Student Hub Zone A"

    # Passive scan packet with no name yet, 4-byte Arduino payload with byte 3 == 0 (loud, 1480 ppm)
    unnamed_dev = FakeBLEDevice(name=None, address="77:88:99:AA:BB:CC")
    adv2 = FakeAdvertisementData(
        local_name=None,
        manufacturer_data={COMPANY_ID: make_arduino_payload(1, 1480, unused=0)},
    )
    stored2 = receiver.process_advertisement(unnamed_dev, adv2)
    assert stored2 is not None
    assert stored2["noise"] == 1
    assert stored2["co2_ppm"] == 1480
    assert stored2["status"] == "loud"

    status = receiver.get_status()
    assert status["readings_saved"] == 2
    assert status["arduino_connected"] is True
    assert status["last_seen"] is not None


def test_unnamed_nonzero_byte3_rejected_and_wrong_name_evicts_address(tmp_path: Path) -> None:
    """Unnamed 0xFFFF packets require byte 3 == 0, and non-matching named packets evict cached address."""
    db_file = tmp_path / "ble_address_evict.db"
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
    assert rejected is None
    assert receiver.get_status()["matched_device_address"] is None

    # 2. Unnamed 4-byte packet with byte 3 == 0 -> provisionally accepted
    accepted = receiver.process_advertisement(
        unnamed_bad,
        FakeAdvertisementData(
            local_name=None,
            manufacturer_data={COMPANY_ID: make_arduino_payload(0, 520, unused=0)},
        ),
    )
    assert accepted is not None
    assert receiver.get_status()["matched_device_address"] == "AA:BB:CC:11:22:33"

    # 3. Scan response reveals the address actually belongs to "OtherDevice" -> evicted!
    named_other = FakeBLEDevice(name="OtherDevice", address="AA:BB:CC:11:22:33")
    evicted = receiver.process_advertisement(
        named_other,
        FakeAdvertisementData(
            local_name="OtherDevice",
            manufacturer_data={COMPANY_ID: make_arduino_payload(1, 900, unused=0)},
        ),
    )
    assert evicted is None
    assert receiver.get_status()["matched_device_address"] is None

    # Also verify a previously known address is evicted if it renames away from UNO-Q-Beacon
    known_dev = FakeBLEDevice(name="UNO-Q-Beacon", address="DD:EE:FF:00:11:22")
    assert (
        receiver.process_advertisement(
            known_dev,
            FakeAdvertisementData(
                local_name="UNO-Q-Beacon",
                manufacturer_data={COMPANY_ID: make_arduino_payload(0, 600)},
            ),
        )
        is not None
    )
    assert receiver.get_status()["matched_device_address"] == "DD:EE:FF:00:11:22"

    renamed_dev = FakeBLEDevice(name="NotArduino", address="DD:EE:FF:00:11:22")
    assert (
        receiver.process_advertisement(
            renamed_dev,
            FakeAdvertisementData(
                local_name="NotArduino",
                manufacturer_data={COMPANY_ID: make_arduino_payload(0, 600)},
            ),
        )
        is None
    )
    assert receiver.get_status()["matched_device_address"] is None


def test_ble_debounce_prevents_duplicate_rapid_inserts(tmp_path: Path) -> None:
    """Rapid duplicate advertisements within min_record_interval are debounced cleanly."""
    db_file = tmp_path / "ble_debounce.db"
    initialize_database(db_file)

    receiver = ArduinoBLEReceiver(db_path=db_file, min_record_interval=5.0)
    dev = FakeBLEDevice(name="UNO-Q-Beacon", address="AA:BB:CC:00:11:22")
    adv = FakeAdvertisementData(
        local_name="UNO-Q-Beacon",
        manufacturer_data={COMPANY_ID: make_arduino_payload(1, 910)},
    )

    first = receiver.process_advertisement(dev, adv)
    second = receiver.process_advertisement(dev, adv)

    assert first is not None
    assert second is None
    status = receiver.get_status()
    assert status["readings_saved"] == 1
    assert status["packets_debounced"] == 1


def test_malformed_and_unrelated_ble_packets_rejected(tmp_path: Path) -> None:
    """Short, malformed, out-of-range, and unrelated named BLE packets are safely ignored."""
    db_file = tmp_path / "ble_reject.db"
    initialize_database(db_file)

    receiver = ArduinoBLEReceiver(db_path=db_file, min_record_interval=0.0)
    arduino_dev = FakeBLEDevice(name="UNO-Q-Beacon", address="AA:BB:CC:DD:EE:FF")

    # 1. Unrelated company ID (not 0xFFFF) -> ignored without error
    assert (
        receiver.process_advertisement(
            arduino_dev,
            FakeAdvertisementData(manufacturer_data={0x004C: b"\x01\x02\x03\x04"}),
        )
        is None
    )

    # 2. Truncated 0xFFFF payloads (< 3 bytes) -> no struct.error
    for short_payload in (b"", b"\x00", b"\x01\x90"):
        assert (
            receiver.process_advertisement(
                arduino_dev,
                FakeAdvertisementData(manufacturer_data={COMPANY_ID: short_payload}),
            )
            is None
        )

    # 3. Unrelated named BLE device broadcasting 0xFFFF
    other_dev = FakeBLEDevice(name="SomeOtherGadget", address="DE:AD:BE:EF:00:01")
    assert (
        receiver.process_advertisement(
            other_dev,
            FakeAdvertisementData(
                local_name="SomeOtherGadget",
                manufacturer_data={COMPANY_ID: make_arduino_payload(1, 700)},
            ),
        )
        is None
    )

    # 4. Invalid loud byte (e.g. 2 instead of 0 or 1)
    assert (
        receiver.process_advertisement(
            arduino_dev,
            FakeAdvertisementData(
                manufacturer_data={COMPANY_ID: make_arduino_payload(2, 700)}
            ),
        )
        is None
    )

    # 5. Unnamed unknown device with non-4-byte 0xFFFF payload
    unknown_dev = FakeBLEDevice(name=None, address="99:99:99:99:99:99")
    assert (
        receiver.process_advertisement(
            unknown_dev,
            FakeAdvertisementData(
                local_name=None,
                manufacturer_data={COMPANY_ID: b"\x01\xbc\x02\x00\xff\xff"},
            ),
        )
        is None
    )

    status = receiver.get_status()
    assert status["readings_saved"] == 0
    assert status["packets_ignored"] == 6
    assert verify_database_ready(db_file)["total_readings"] == 0


def test_lazy_db_init_and_fastapi_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify lazy DB creation on endpoint access plus /noise, /co2, /noise/compare, and /health."""
    db_file = tmp_path / "lazy_api_test.db"
    monkeypatch.setattr(api_main, "DATABASE", db_file)
    api_main.get_ble_receiver().configure(db_path=db_file, reset_state=True)

    # Reassigning DATABASE does not touch disk until lifespan or an endpoint runs
    assert not db_file.exists()

    with TestClient(api_main.app) as client:
        assert db_file.exists()

        # Root endpoint
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert root_resp.json() == {"message": "MTU Student Hub backend is running"}

        # Health endpoint when BLE scanner has not detected Arduino
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health_data = health_resp.json()
        assert health_data["status"] == "ok"
        assert health_data["database"]["healthy"] is True
        assert health_data["arduino_ble"]["arduino_connected"] is False

        # Manual POST /noise without co2_ppm (backwards compatibility)
        post1 = client.post("/noise", json={"noise": 0, "location": "Study Room 3"})
        assert post1.status_code == 200
        post1_data = post1.json()["data"]
        assert post1_data["noise"] == 0
        assert post1_data["co2_ppm"] is None
        assert post1_data["status"] == "not loud"

        # Compare with only 1 reading -> 404
        cmp_404 = client.get("/noise/compare/Study Room 3")
        assert cmp_404.status_code == 404

        # POST /noise WITH co2_ppm
        post2 = client.post(
            "/noise",
            json={"noise": 1, "co2_ppm": 1250, "location": "Study Room 3"},
        )
        assert post2.status_code == 200
        post2_data = post2.json()["data"]
        assert post2_data["noise"] == 1
        assert post2_data["co2_ppm"] == 1250
        assert post2_data["status"] == "loud"

        # Validation: whitespace-only location -> 422
        bad_loc = client.post("/noise", json={"noise": 0, "location": "   "})
        assert bad_loc.status_code == 422

        # GET /noise returns both readings newest-first
        all_noise = client.get("/noise")
        assert all_noise.status_code == 200
        rows = all_noise.json()
        assert len(rows) == 2
        assert rows[0]["co2_ppm"] == 1250
        assert rows[1]["co2_ppm"] is None

        # GET /noise/compare/{location} (case-insensitive)
        cmp_ok = client.get("/noise/compare/study room 3")
        assert cmp_ok.status_code == 200
        cmp_body = cmp_ok.json()
        assert cmp_body["change"] == "became loud"
        assert cmp_body["previous_noise"] == 0
        assert cmp_body["latest_noise"] == 1

        # GET /co2 returns only non-null CO2 readings with classification
        co2_resp = client.get("/co2")
        assert co2_resp.status_code == 200
        co2_body = co2_resp.json()
        assert co2_body["count"] == 1
        assert co2_body["latest"]["co2_ppm"] == 1250
        assert co2_body["latest"]["co2_status"] == "poor"


def test_ordered_boot_sequence_with_disconnected_arduino(tmp_path: Path) -> None:
    """Boot runs Stage 1 -> Stage 2 -> Stage 3 and reverse shutdown cleanly when Arduino is absent."""

    class IdleScanner:
        def __init__(self, detection_callback: Any = None, **_kwargs: Any) -> None:
            self.callback = detection_callback
            self.started = False

        async def start(self) -> None:
            self.started = True

        async def stop(self) -> None:
            self.started = False

    db_file = tmp_path / "boot_idle.db"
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

    assert report.events == [
        "stage1_db_ready",
        "stage2_api_ready",
        "stage3_ble_ready",
        "shutdown_stage3_ble",
        "shutdown_stage2_api",
        "shutdown_stage1_db",
    ]
    assert report.stage2_health is not None
    assert report.stage2_health["arduino_ble"]["scanning"] is False

    assert report.final_health is not None
    assert report.final_health["arduino_ble"]["scanning"] is True
    assert report.final_health["arduino_ble"]["bluetooth_available"] is True
    assert report.final_health["arduino_ble"]["arduino_connected"] is False


def test_ordered_boot_sequence_when_bluetooth_adapter_unavailable(tmp_path: Path) -> None:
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

    db_file = tmp_path / "boot_no_bt.db"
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

    assert stop_called_on_unstarted is False
    assert report.events == [
        "stage1_db_ready",
        "stage2_api_ready",
        "stage3_ble_ready",
        "shutdown_stage3_ble",
        "shutdown_stage2_api",
        "shutdown_stage1_db",
    ]
    assert report.final_health is not None
    ble_info = report.final_health["arduino_ble"]
    assert ble_info["bluetooth_available"] is False
    assert ble_info["scanner_state"] == "bluetooth_unavailable"
    assert ble_info["arduino_connected"] is False
    assert "BleakError" in (ble_info["last_error"] or "")


def test_mid_runtime_bluetooth_watcher_aborted_updates_health_and_retries(
    tmp_path: Path,
) -> None:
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
            db_path=tmp_path / "watcher_abort.db",
            monitor_interval=0.04,
            retry_interval=0.08,
            scanner_factory=AbortableScanner,
        )
        try:
            st1 = await receiver.start()
            assert st1["scanning"] is True
            assert st1["bluetooth_available"] is True

            # Trigger mid-runtime OS Bluetooth disable (WinRT watcher -> ABORTED)
            instances[0].status_obj.name = "ABORTED"

            # Wait briefly for monitor loop to detect ABORTED and enter retry state
            deadline = asyncio.get_running_loop().time() + 1.0
            saw_unavailable = False
            while asyncio.get_running_loop().time() < deadline:
                cur = receiver.get_status()
                if cur["scanner_state"] == "bluetooth_unavailable":
                    saw_unavailable = True
                    assert cur["bluetooth_available"] is False
                    assert cur["scanning"] is False
                    break
                await asyncio.sleep(0.02)

            assert saw_unavailable is True
            assert instances[0].stopped is True

            # Next retry (instance #3) succeeds and restores scanning=True!
            deadline2 = asyncio.get_running_loop().time() + 1.5
            recovered = False
            while asyncio.get_running_loop().time() < deadline2:
                cur = receiver.get_status()
                if len(instances) >= 3 and cur["scanning"] is True:
                    recovered = True
                    assert cur["bluetooth_available"] is True
                    break
                await asyncio.sleep(0.02)

            assert recovered is True
        finally:
            await receiver.stop()

    asyncio.run(_exercise())


def test_duplicate_port_bind_fails_in_stage2_before_stage3_scanner(
    tmp_path: Path,
) -> None:
    """Binding an already-occupied port fails in Stage 2 before Stage 3 BLE scanner starts."""
    assert _format_api_url("0.0.0.0", 8000) == "http://127.0.0.1:8000"
    assert _format_api_url("::", 8000) == "http://[::1]:8000"
    assert _format_api_url("::1", 8000) == "http://[::1]:8000"

    stage3_instantiated = False

    class NeverReachedScanner:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            nonlocal stage3_instantiated
            stage3_instantiated = True

    occupied_sock = _bind_server_socket("127.0.0.1", 0)
    occupied_port = int(occupied_sock.getsockname()[1])
    try:
        with pytest.raises(OSError):
            asyncio.run(
                run_boot_sequence(
                    host="127.0.0.1",
                    port=occupied_port,
                    db_path=tmp_path / "port_conflict.db",
                    verify_only=True,
                    scanner_factory=NeverReachedScanner,
                )
            )
    finally:
        occupied_sock.close()

    assert stage3_instantiated is False


def test_managed_uvicorn_server_preserves_signal_handlers(tmp_path: Path) -> None:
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
            assert signal.getsignal(signal.SIGINT) is _custom_sigint_handler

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
                db_path=tmp_path / "sig_test.db",
                verify_only=False,
                arduino_probe_seconds=0.05,
                scanner_factory=QuickIdleScanner,
                external_stop_event=stop_evt,
            )
            assert callable(handler_during_stage3)
            assert handler_during_stage3 is not _custom_sigint_handler
            assert report.events == [
                "stage1_db_ready",
                "stage2_api_ready",
                "stage3_ble_ready",
                "shutdown_stage3_ble",
                "shutdown_stage2_api",
                "shutdown_stage1_db",
            ]

        asyncio.run(_boot_and_stop())
        assert signal.getsignal(signal.SIGINT) is _custom_sigint_handler
        assert sentinel_called is False
    finally:
        signal.signal(signal.SIGINT, original_handler)


def test_ordered_boot_streams_simulated_arduino_packets_into_sqlite(tmp_path: Path) -> None:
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

    db_file = tmp_path / "boot_streaming.db"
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

    assert report.final_health is not None
    assert report.final_health["arduino_ble"]["arduino_connected"] is True
    assert report.final_health["arduino_ble"]["readings_saved"] == 1
    assert verify_database_ready(db_file)["total_readings"] == 1


def test_boot_aborts_if_stage1_database_fails(tmp_path: Path) -> None:
    """If Stage 1 DB initialization fails, boot aborts immediately before Stage 2 or 3."""
    invalid_db_dir = tmp_path / "is_a_directory"
    invalid_db_dir.mkdir()
    stage2_or_3_called = False

    class ShouldNeverStartScanner:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            nonlocal stage2_or_3_called
            stage2_or_3_called = True

    with pytest.raises((sqlite3.OperationalError, OSError, RuntimeError)):
        asyncio.run(
            run_boot_sequence(
                host="127.0.0.1",
                port=0,
                db_path=invalid_db_dir,
                verify_only=True,
                scanner_factory=ShouldNeverStartScanner,
            )
        )

    assert stage2_or_3_called is False
