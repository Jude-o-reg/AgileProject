#include <ArduinoBLE.h>

const int DIGITAL_PIN = 2;
const int ANALOG_PIN = A2;
int counter;
uint8_t loud;
uint16_t co2_ppm = 700;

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

void simulate_co2() {
  if (co2_ppm <= 400 && !loud) {
    co2_ppm += random(20);
  } else if (co2_ppm <= 2000 && loud){
    co2_ppm += random(-20,50);
  } else if (co2_ppm >= 400 && !loud){
    co2_ppm += random(-40,20);
  } else if (co2_ppm >= 2000 && loud){
    co2_ppm -= random(20);
  }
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

  simulate_co2();

  Serial.println(co2_ppm);

  memcpy(advPayload, &loud, sizeof(loud)); 
  memcpy(advPayload + sizeof(loud), &co2_ppm, sizeof(co2_ppm));
  
  BLE.stopAdvertise();
  BLE.setManufacturerData(0xFFFF, advPayload, sizeof(advPayload));
  BLE.advertise();
  delay(1000);
}
