
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import sqlite3

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


app = FastAPI(
    title="MTU Student Hub API",
    description="Backend API for the MTU Student Hub project",
    version="0.5.0"
)

DATABASE = Path(__file__).resolve().parent / "sensor_data.db"


# Arduino only sends 0 or 1.
# Location is optional until the Arduino device is assigned to a room.
class NoiseReading(BaseModel):
    noise: Literal[0, 1]
    location: str = Field(default="Unknown", min_length=1, max_length=100)


def create_database():
    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    # Separate table so old dB readings are not deleted or mixed in.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS binary_noise_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            noise INTEGER NOT NULL CHECK (noise IN (0, 1)),
            location TEXT NOT NULL,
            status TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)

    connection.commit()
    connection.close()


def classify_noise(noise):
    # Interpret the Arduino's binary output.
    if noise == 0:
        return "not loud"
    return "loud"


create_database()


@app.get("/")
def root():
    return {"message": "MTU Student Hub backend is running"}


@app.post("/noise")
def add_noise_reading(reading: NoiseReading):
    # API creates the timestamp when the reading is received.
    timestamp = datetime.now(timezone.utc).isoformat()

    location = reading.location.strip()

    if not location:
        raise HTTPException(
            status_code=422,
            detail="Location cannot be empty"
        )

    status = classify_noise(reading.noise)

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cursor.execute("""
        INSERT INTO binary_noise_readings
        (noise, location, status, timestamp)
        VALUES (?, ?, ?, ?)
    """, (
        reading.noise,
        location,
        status,
        timestamp
    ))

    reading_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return {
        "message": "Noise reading stored successfully",
        "data": {
            "id": reading_id,
            "noise": reading.noise,
            "location": location,
            "status": status,
            "timestamp": timestamp
        }
    }


@app.get("/noise")
def get_noise_readings():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    cursor.execute("""
        SELECT id, noise, location, status, timestamp
        FROM binary_noise_readings
        ORDER BY id DESC
    """)

    readings = [dict(row) for row in cursor.fetchall()]

    connection.close()

    return readings


@app.get("/noise/compare/{location}")
def compare_noise_readings(location: str):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    # Get the two newest readings from the same location.
    cursor.execute("""
        SELECT noise, status, timestamp
        FROM binary_noise_readings
        WHERE LOWER(location) = LOWER(?)
        ORDER BY id DESC
        LIMIT 2
    """, (location,))

    readings = cursor.fetchall()
    connection.close()

    if len(readings) < 2:
        raise HTTPException(
            status_code=404,
            detail="Not enough readings to compare"
        )

    latest = readings[0]
    previous = readings[1]

    # Compare binary noise states.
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
        "previous_status": previous["status"],
        "latest_status": latest["status"],
        "change": change
    }
