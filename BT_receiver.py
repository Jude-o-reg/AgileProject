import asyncio
import struct

from bleak import BleakScanner

COMPANY_ID = 0xFFFF


def advertisement_callback(device, advertisement_data):
    if COMPANY_ID in advertisement_data.manufacturer_data:
        raw_bytes = advertisement_data.manufacturer_data[COMPANY_ID]

        loud, co2_ppm = struct.unpack("<BH", raw_bytes[:3])

        device_name = device.name or "Unknown Device"
        print(f"Received from {device_name} -> Loud: {loud}, CO2: {co2_ppm} ppm")


async def main():
    print("Scanning for 1-byte data from Arduino...")
    scanner = BleakScanner(detection_callback=advertisement_callback)

    await scanner.start()
    # Keep scanning until manually stopped (Ctrl+C)
    while True:
        await asyncio.sleep(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nScanning stopped.")
