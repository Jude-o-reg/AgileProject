#include <ArduinoBLE.h>

const int DIGITAL_PIN = 2;
const int ANALOG_PIN = A2;
int counter;
uint8_t loud;

uint8_t advPayload[4];

void setup() {
  Serial.begin(9600);
  pinMode(DIGITAL_PIN, INPUT);
  analogReadResolution(12);

  if (!BLE.begin()) {
    Serial.println("Starting BLE failed!");
    while (1);
  }

  BLE.setLocalName("UNO-Q-Beacon");
  
  Serial.println("BLE Advertisement Beacon Active...");
}

void loop() {
  if (digitalRead(DIGITAL_PIN)) {
    counter++;
  }

  if (!digitalRead(DIGITAL_PIN)) {
    counter = 0;
    loud = 0;
  }

  if (counter > 15) {
    Serial.println("It's too loud");
    loud = 1;
  }  

  memcpy(advPayload, &loud, sizeof(loud)); 
  
  BLE.stopAdvertise();
  BLE.setManufacturerData(0xFFFF, advPayload, sizeof(advPayload));
  BLE.advertise();
  delay(2000);
}
