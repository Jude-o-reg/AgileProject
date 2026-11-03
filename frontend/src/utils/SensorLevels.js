const THRESHOLDS = {
    noise: { good: 50, ok: 70 },        // dB
    airQuality: { good: 50, ok: 100 },  // AQI
};

export function getLevel(sensor, value) {
    if (value === null || value === undefined) return null; // no reading yet

    const { good, ok } = THRESHOLDS[sensor];

    if (value <= good) return 'good';
    if (value <= ok) return 'ok';
    return 'bad';
}