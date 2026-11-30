// src/data/SensorData.js
export const controllers = [
  { id: 'mc1', name: 'Microcontroller 1', location: 'Library' },
  { id: 'mc2', name: 'Microcontroller 2', location: 'Student Hub' },
];

// Fake but repeatable data (no Math.random, so it doesn't change on every render)
const HOURS = Array.from({ length: 13 }, (_, i) => i + 8); // 08:00 to 20:00

function mockToday(noiseBase, aqiBase) {
  return HOURS.map((h) => ({
    time: `${String(h).padStart(2, '0')}:00`,
    noise: Math.round(noiseBase + 12 * Math.sin(h / 2.5)),
    airQuality: Math.round(aqiBase + 20 * Math.sin(h / 3)),
  }));
}

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function mockWeek(noiseBase, aqiBase) {
  return DAYS.map((day, i) => ({
    day,
    noise: Math.round(noiseBase + 8 * Math.cos(i)),
    airQuality: Math.round(aqiBase + 15 * Math.cos(i * 1.3)),
  }));
}

// Keyed by controller id. Later this comes from your backend in the same shape.
export const sensorData = {
  mc1: { today: mockToday(52, 55), week: mockWeek(52, 55) },
  mc2: { today: mockToday(38, 40), week: mockWeek(38, 40) },
};
