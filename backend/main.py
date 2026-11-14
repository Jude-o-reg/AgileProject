from datetime import datetime, timezone
import sqlite3

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


app = FastAPI(
    title="MTU Student Hub API",
    description="Backend API for the MTU Student Hub project",
    version="0.4.0"
)


DATABASE = "sensor_data.db"


class NoiseReading(BaseModel):
    noise_db: float = Field(ge=0, le=140)
    location: str = Field(min_length=1, max_length=100)


def create_database():
    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS noise_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            noise_db REAL NOT NULL,
            location TEXT NOT NULL,
            status TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)

    connection.commit()
    connection.close()


def clean_noise_value(noise_db: float):
    # Current sensor readings are roughly 44-66 dB.
    # Values far outside the expected range are treated as clear outliers.
    if noise_db < 40 or noise_db > 80:
        raise HTTPException(
            status_code=422,
            detail="Noise reading rejected as a clear outlier"
        )

    return round(noise_db, 1)


def classify_noise(noise_db: float):
    if noise_db < 50:
        return "good"
    elif noise_db < 60:
        return "medium"
    else:
        return "poor"


create_database()


@app.get("/")
def root():
    return {
        "message": "MTU Student Hub backend is running"
    }


@app.post("/noise")
def add_noise_reading(reading: NoiseReading):
    cleaned_noise = clean_noise_value(reading.noise_db)
    cleaned_location = reading.location.strip()

    status = classify_noise(cleaned_noise)
    timestamp = datetime.now(timezone.utc).isoformat()

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()

    cursor.execute(
        """
        INSERT INTO noise_readings
        (noise_db, location, status, timestamp)
        VALUES (?, ?, ?, ?)
        """,
        (
            cleaned_noise,
            cleaned_location,
            status,
            timestamp
        )
    )

    reading_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return {
        "message": "Noise reading cleaned and stored successfully",
        "data": {
            "id": reading_id,
            "noise_db": cleaned_noise,
            "location": cleaned_location,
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
        SELECT id, noise_db, location, status, timestamp
        FROM noise_readings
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

    cursor.execute("""
        SELECT noise_db, status, timestamp
        FROM noise_readings
        WHERE LOWER(location) = LOWER(?)
        ORDER BY id DESC
        LIMIT 2
    """, (location,))

    readings = cursor.fetchall()

    connection.close()

    if len(readings) < 2:
        raise HTTPException(
            status_code=404,
            detail="Not enough readings to compare for this location"
        )

    latest = readings[0]
    previous = readings[1]

    difference = round(
        latest["noise_db"] - previous["noise_db"],
        1
    )

    if difference > 1:
        change = "louder"
    elif difference < -1:
        change = "quieter"
    else:
        change = "about the same"

    return {
        "location": location,
        "previous_db": previous["noise_db"],
        "latest_db": latest["noise_db"],
        "difference_db": difference,
        "change": change
    }