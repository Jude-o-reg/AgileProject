
import json
import time
from urllib.request import Request, urlopen
from urllib.error import URLError

API_URL = "http://127.0.0.1:8000/noise"

# 10 example Arduino readings repeated to create 100 samples.
# Replace this with actual recorded sensor data later.
pattern = [0, 0, 1, 1, 0, 0, 1, 0, 1, 0]
samples = pattern * 10

print(f"Loaded {len(samples)} simulated readings.")
print("Press Ctrl + C to stop.")

count = 0

try:
    while True:
        for noise in samples:
            # Identify these records as simulated using a separate location.
            data = {
                "noise": noise,
                "location": "Library-Simulation"
            }

            request = Request(
                API_URL,
                data=json.dumps(data).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )

            try:
                with urlopen(request, timeout=5) as response:
                    result = json.load(response)

                count += 1
                print(
                    f"Reading {count}: "
                    f"noise={noise}, "
                    f"status={result['data']['status']}, "
                    f"time={result['data']['timestamp']}"
                )

            except URLError as error:
                print(f"Could not send reading: {error}")
                raise SystemExit(1)

            # Send one reading every second.
            time.sleep(1)

except KeyboardInterrupt:
    print("\nSimulation stopped.")
