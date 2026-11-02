from datetime import datetime, timezone
import sqlite3

from fastapi import FastAPI
from pydantic import BaseModel, Field


app = FastAPI(
    title="MTU Student Hub API",
    description="Backend API for the MTU Student Hub project",
    version="0.3.0"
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


def classify_noise(noise_db: float):
    if noise_db < 50:
        return "quiet"
    elif noise_db < 60:
        return "moderate"
    else:
        return "loud"


create_database()


@app.get("/")
def root():
    return {
        "message": "MTU Student Hub backend is running"
    }


@app.post("/noise")
def add_noise_reading(reading: NoiseReading):
    cleaned_location = reading.location.strip()
    status = classify_noise(reading.noise_db)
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
            reading.noise_db,
            cleaned_location,
            status,
            timestamp
        )
    )

    reading_id = cursor.lastrowid

    connection.commit()
    connection.close()

    return {
        "message": "Noise reading stored successfully",
        "data": {
            "id": reading_id,
            "noise_db": reading.noise_db,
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