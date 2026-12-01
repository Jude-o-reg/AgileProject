"""FastAPI backend for the MTU Student Hub sensor platform."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
from pathlib import Path
import sys
import threading
from typing import AsyncIterator, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from BT_receiver import get_ble_receiver
from database import (
    classify_co2,
    classify_noise,
    db_connection,
    get_default_db_path,
    initialize_database,
    insert_sensor_reading,
    verify_database_ready,
)

DATABASE: Path = get_default_db_path()
_db_init_lock = threading.Lock()
_initialized_db_paths: set[Path] = set()


def _get_active_database() -> Path:
    return Path(DATABASE).resolve()


get_ble_receiver().configure(db_path_getter=_get_active_database)


class NoiseReading(BaseModel):
    """Sensor reading payload supporting binary noise and optional CO2 ppm."""

    noise: Literal[0, 1]
    co2_ppm: int | None = Field(default=None, ge=0)
    location: str = Field(default="Unknown", min_length=1, max_length=100)


def create_database(db_path: Path | str | None = None) -> dict:
    """Initialize or migrate the SQLite database schema."""
    target = Path(db_path).expanduser().resolve() if db_path is not None else _get_active_database()
    result = initialize_database(target)
    with _db_init_lock:
        _initialized_db_paths.add(target)
    return result


def _ensure_active_database() -> Path:
    """Lazily initialize DATABASE on first endpoint/lifespan access without import-time I/O."""
    target = _get_active_database()
    with _db_init_lock:
        needs_init = target not in _initialized_db_paths or not target.exists()
    if needs_init:
        create_database(target)
    return target


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Ensure DB readiness on startup and optionally manage standalone BLE lifecycle."""
    orchestrated = os.environ.get("BOOT_ORCHESTRATED") == "1"
    if not orchestrated:
        _ensure_active_database()

    auto_ble = not orchestrated and os.environ.get("AUTO_START_BLE") == "1"
    receiver = get_ble_receiver()
    if auto_ble:
        await receiver.start()
    try:
        yield
    finally:
        if auto_ble:
            await receiver.stop()


app = FastAPI(
    title="MTU Student Hub API",
    description="Backend API for the MTU Student Hub project (Noise + CO2 BLE Sensor Hub)",
    version="0.6.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "MTU Student Hub backend is running"}


@app.get("/health")
def health_check() -> dict:
    """Report SQLite database readiness and live Arduino BLE receiver state."""
    try:
        db_health = verify_database_ready(DATABASE)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Database unhealthy: {exc}",
        ) from exc

    ble_status = get_ble_receiver().get_status()
    return {
        "status": "ok",
        "database": db_health,
        "arduino_ble": ble_status,
    }


@app.post("/noise")
def add_noise_reading(reading: NoiseReading) -> dict:
    location = reading.location.strip()
    if not location:
        raise HTTPException(
            status_code=422,
            detail="Location cannot be empty",
        )

    target_db = _ensure_active_database()
    stored = insert_sensor_reading(
        noise=reading.noise,
        co2_ppm=reading.co2_ppm,
        location=location,
        db_path=target_db,
    )

    return {
        "message": "Noise reading stored successfully",
        "data": stored,
    }


@app.get("/noise")
def get_noise_readings() -> list[dict]:
    target_db = _ensure_active_database()
    with db_connection(target_db) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT id, noise, co2_ppm, location, status, timestamp
            FROM binary_noise_readings
            ORDER BY id DESC
            """
        )
        return [dict(row) for row in cursor.fetchall()]


@app.get("/noise/compare/{location}")
def compare_noise_readings(location: str) -> dict:
    target_db = _ensure_active_database()
    with db_connection(target_db) as connection:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT noise, co2_ppm, status, timestamp
            FROM binary_noise_readings
            WHERE LOWER(location) = LOWER(?)
            ORDER BY id DESC
            LIMIT 2
            """,
            (location,),
        )
        readings = cursor.fetchall()

    if len(readings) < 2:
        raise HTTPException(
            status_code=404,
            detail="Not enough readings to compare",
        )

    latest = readings[0]
    previous = readings[1]

    if previous["noise"] == 0 and latest["noise"] == 1:
        change = "became loud"
    elif previous["noise"] == 1 and latest["noise"] == 0:
        change = "became quiet"
    else:
        change = "unchanged"

    return {
        "location": location,
        "previous_noise": previous["noise"],
        "latest_noise": latest["noise"],
        "previous_co2_ppm": previous["co2_ppm"],
        "latest_co2_ppm": latest["co2_ppm"],
        "previous_status": previous["status"],
        "latest_status": latest["status"],
        "change": change,
    }


@app.get("/co2")
def get_co2_readings(
    location: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    """Return latest CO2 readings (ppm) and air-quality classification."""
    target_db = _ensure_active_database()
    with db_connection(target_db) as connection:
        cursor = connection.cursor()
        if location and location.strip():
            cursor.execute(
                """
                SELECT id, co2_ppm, noise, location, status, timestamp
                FROM binary_noise_readings
                WHERE co2_ppm IS NOT NULL AND LOWER(location) = LOWER(?)
                ORDER BY id DESC
                LIMIT ?
                """,
                (location.strip(), limit),
            )
        else:
            cursor.execute(
                """
                SELECT id, co2_ppm, noise, location, status, timestamp
                FROM binary_noise_readings
                WHERE co2_ppm IS NOT NULL
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            )

        readings = []
        for row in cursor.fetchall():
            item = dict(row)
            item["co2_status"] = classify_co2(item["co2_ppm"])
            readings.append(item)

    return {
        "count": len(readings),
        "latest": readings[0] if readings else None,
        "readings": readings,
    }


if __name__ == "__main__":
    sys.modules.setdefault("main", sys.modules[__name__])
    from boot import main as boot_main

    raise SystemExit(boot_main())
