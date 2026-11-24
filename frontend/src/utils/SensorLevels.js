// src/utils/SensorLevels.js
export const SENSORS = {
  // Noise is shown as Good / Bad only (no numbers). Bad above the "good" limit.
  noise: { label: 'Noise level', unit: 'dB', good: 55, showValue: false },
  // Air quality keeps three levels and shows its figures.
  airQuality: { label: 'Air quality', unit: 'AQI', good: 50, medium: 100, showValue: true },
};

export const LEVEL_STYLES = {
  good:   { text: 'Good',   badge: 'bg-green-100 text-green-800', dot: 'bg-green-500' },
  medium: { text: 'Medium', badge: 'bg-amber-100 text-amber-800', dot: 'bg-amber-500' },
  bad:    { text: 'Bad',    badge: 'bg-red-100 text-red-800',     dot: 'bg-red-500' },
};

export const NO_DATA = { text: 'No data', badge: 'bg-slate-100 text-slate-500', dot: 'bg-slate-400' };

export function getLevel(sensor, value) {
  if (value === null || value === undefined) return null;
  const { good, medium } = SENSORS[sensor];
  if (value <= good) return 'good';
  if (medium === undefined) return 'bad'; // two-level sensor (noise)
  if (value <= medium) return 'medium';
  return 'bad';
}

// "Up to 50 AQI", "51–100 AQI", "Over 100 AQI" (only used for sensors that show figures)
export function getRangeText(sensor, level) {
  const { unit, good, medium } = SENSORS[sensor];
  if (level === 'good') return `Up to ${good} ${unit}`;
  if (level === 'medium') return `${good + 1}–${medium} ${unit}`;
  return `Over ${medium ?? good} ${unit}`;
}

const NOISE_TEXT = {
  good: 'Quiet enough for focused study.',
  bad: 'Loud. Hard to concentrate, so consider another space.',
};

const AIR_TEXT = {
  good: 'Air quality is healthy.',
  medium: 'Air is acceptable but getting stuffy. Opening a window or door can help.',
  bad: 'Air quality is poor. Ventilate the room or move elsewhere.',
};

export function getInterpretation(noise, airQuality) {
  const n = getLevel('noise', noise);
  const a = getLevel('airQuality', airQuality);

  if (!n && !a) {
    return { headline: 'Waiting for data', details: ['This controller has not sent a reading yet.'] };
  }

  const levels = [n, a].filter(Boolean);
  let headline = 'Good space to study right now';
  if (levels.includes('bad')) headline = 'Not ideal right now';
  else if (levels.includes('medium')) headline = 'Acceptable, with some drawbacks';

  const details = [];
  if (n) details.push(NOISE_TEXT[n]);
  if (a) details.push(AIR_TEXT[a]);
  return { headline, details };
}
