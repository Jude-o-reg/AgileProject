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


  delay(2000);
}
