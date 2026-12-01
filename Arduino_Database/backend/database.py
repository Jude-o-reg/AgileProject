"""Shared SQLite persistence and migration helpers for sensor data."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Iterator

DEFAULT_DB_FILENAME = "sensor_data.db"
REQUIRED_COLUMNS = {"id", "noise", "co2_ppm", "location", "status", "timestamp"}


def get_default_db_path() -> Path:
    """Resolve the default SQLite database path, honoring SENSOR_DB_PATH if set."""
    env_path = os.environ.get("SENSOR_DB_PATH")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return Path(
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            DEFAULT_DB_FILENAME,
        )
    )


def resolve_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve an explicit db_path or fall back to get_default_db_path()."""
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    return get_default_db_path()


def classify_noise(noise: int) -> str:
    """Interpret the Arduino's binary noise output (0 = not loud, 1 = loud)."""
    if noise == 0:
        return "not loud"
    return "loud"


def classify_co2(co2_ppm: int | None) -> str | None:
    """Classify indoor CO2 concentration (ppm) into human-readable air quality."""
    if co2_ppm is None:
        return None
    if co2_ppm < 800:
        return "good"
    if co2_ppm < 1200:
        return "moderate"
    return "poor"


@contextmanager
def db_connection(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection configured for safe concurrent reader/writer access."""
    resolved = resolve_db_path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(resolved), timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA busy_timeout = 10000;")
        connection.execute("PRAGMA synchronous = NORMAL;")
        yield connection
    finally:
        connection.close()


def initialize_database(db_path: Path | str | None = None) -> dict:
    """Create or migrate the sensor SQLite schema and enable WAL mode."""
    resolved = resolve_db_path(db_path)
    migrated_co2 = False

    with db_connection(resolved) as connection:
        cursor = connection.cursor()
        journal_row = cursor.execute("PRAGMA journal_mode = WAL;").fetchone()
        journal_mode = str(journal_row[0]) if journal_row else "unknown"

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS binary_noise_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                noise INTEGER NOT NULL CHECK (noise IN (0, 1)),
                co2_ppm INTEGER CHECK (co2_ppm IS NULL OR co2_ppm >= 0),
                location TEXT NOT NULL,
                status TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )

        columns = {
            row["name"]
            for row in cursor.execute("PRAGMA table_info(binary_noise_readings);").fetchall()
        }
        if "co2_ppm" not in columns:
            cursor.execute(
                "ALTER TABLE binary_noise_readings ADD COLUMN co2_ppm INTEGER;"
            )
            migrated_co2 = True

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_binary_noise_location_id
            ON binary_noise_readings (location COLLATE NOCASE, id DESC)
            """
        )
        connection.commit()

    return {
        "path": str(resolved),
        "journal_mode": journal_mode,
        "migrated_co2_column": migrated_co2,
    }


def verify_database_ready(db_path: Path | str | None = None) -> dict:
    """Verify SQLite connectivity, schema completeness, and read/write readiness."""
    resolved = resolve_db_path(db_path)
    if not resolved.exists():
        raise RuntimeError(f"Database file does not exist: {resolved}")

    with db_connection(resolved) as connection:
        cursor = connection.cursor()
        ping = cursor.execute("SELECT 1;").fetchone()
        if not ping or ping[0] != 1:
            raise RuntimeError("Database ping query failed")

        columns = {
            row["name"]
            for row in cursor.execute("PRAGMA table_info(binary_noise_readings);").fetchall()
        }
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise RuntimeError(
                f"Table binary_noise_readings missing columns: {sorted(missing)}"
            )

        journal_row = cursor.execute("PRAGMA journal_mode;").fetchone()
        journal_mode = str(journal_row[0]) if journal_row else "unknown"

        count_row = cursor.execute(
            "SELECT COUNT(*) FROM binary_noise_readings;"
        ).fetchone()
        total_readings = int(count_row[0]) if count_row else 0

    return {
        "healthy": True,
        "path": str(resolved),
        "journal_mode": journal_mode,
        "total_readings": total_readings,
    }


def insert_sensor_reading(
    *,
    noise: int,
    location: str = "Unknown",
    co2_ppm: int | None = None,
    timestamp: str | None = None,
    db_path: Path | str | None = None,
) -> dict:
    """Validate and insert a binary noise + optional CO2 reading into SQLite."""
    if isinstance(noise, bool) or noise not in (0, 1):
        raise ValueError(f"Invalid noise value {noise!r}; expected integer 0 or 1")
    if co2_ppm is not None and (isinstance(co2_ppm, bool) or int(co2_ppm) < 0):
        raise ValueError(f"Invalid co2_ppm value {co2_ppm!r}; expected >= 0 or None")

    clean_location = location.strip()
    if not clean_location:
        raise ValueError("Location cannot be empty")

    clean_co2 = int(co2_ppm) if co2_ppm is not None else None
    recorded_at = timestamp or datetime.now(timezone.utc).isoformat()
    status = classify_noise(int(noise))

    with db_connection(db_path) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO binary_noise_readings
            (noise, co2_ppm, location, status, timestamp)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(noise), clean_co2, clean_location, status, recorded_at),
        )
        reading_id = cursor.lastrowid
        connection.commit()

    return {
        "id": reading_id,
        "noise": int(noise),
        "co2_ppm": clean_co2,
        "location": clean_location,
        "status": status,
        "timestamp": recorded_at,
    }
