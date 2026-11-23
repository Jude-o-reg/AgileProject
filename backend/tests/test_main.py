
import unittest
import tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
import main


class TestNoiseAPI(unittest.TestCase):

    def setUp(self):
        # Create a separate temporary database for testing.
        self.temp_dir = tempfile.TemporaryDirectory()
        test_database = Path(self.temp_dir.name) / "test_noise.db"

        self.db_patch = patch.object(main, "DATABASE", test_database)
        self.db_patch.start()

        main.create_database()
        self.client = TestClient(main.app)

    def tearDown(self):
        # Clean up after each test.
        self.client.close()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_not_loud(self):
        response = self.client.post(
            "/noise",
            json={"noise": 0, "location": "Library"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["status"], "not loud")

    def test_loud(self):
        response = self.client.post(
            "/noise",
            json={"noise": 1, "location": "Library"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["status"], "loud")

    def test_invalid_noise(self):
        # Arduino should only send 0 or 1.
        for value in [-1, 2, 100]:
            with self.subTest(value=value):
                response = self.client.post(
                    "/noise",
                    json={"noise": value, "location": "Library"}
                )

                self.assertEqual(response.status_code, 422)

    def test_timestamp(self):
        response = self.client.post(
            "/noise",
            json={"noise": 1, "location": "Library"}
        )

        timestamp = response.json()["data"]["timestamp"]

        # Verify the timestamp is valid and includes a timezone.
        parsed = datetime.fromisoformat(timestamp)
        self.assertIsNotNone(parsed.tzinfo)

    def test_database_storage(self):
        self.client.post(
            "/noise",
            json={"noise": 1, "location": "Library"}
        )

        response = self.client.get("/noise")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        self.assertEqual(response.json()[0]["noise"], 1)

    def test_noise_comparison(self):
        # First reading: not loud.
        self.client.post(
            "/noise",
            json={"noise": 0, "location": "Library"}
        )

        # Second reading: loud.
        self.client.post(
            "/noise",
            json={"noise": 1, "location": "Library"}
        )

        response = self.client.get("/noise/compare/Library")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["change"], "became loud")

    def test_not_enough_readings(self):
        self.client.post(
            "/noise",
            json={"noise": 1, "location": "Library"}
        )

        response = self.client.get("/noise/compare/Library")

        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
