// src/pages/MicrocontrollerPage.jsx
import { useEffect, useMemo, useState } from 'react';
import MicroControllerCard from '../components/MicroControllerCard';
import InterpretationBox from '../components/InterpretationBox';
import DayChart from '../components/DayChart';
import WeeklyAverages from '../components/WeeklyAverages';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';
const DEFAULT_LOCATIONS = [
  'Le Cheile Ground Floor',
  'Le Cheile First Floor',
  'Overflow Canteen',
];
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

function formatTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export default function MicrocontrollerPage() {
  const [readings, setReadings] = useState([]);
  const [selectedLoc, setSelectedLoc] = useState(DEFAULT_LOCATIONS[0]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const res = await fetch(`${API_URL}/noise`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (active) {
          setReadings(Array.isArray(data) ? data : []);
          setError(null);
        }
      } catch (err) {
        if (active) setError(`Could not reach sensor API at ${API_URL}`);
      }
    }
    load();
    const timer = setInterval(load, 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  const locations = useMemo(() => {
    const seen = new Set(DEFAULT_LOCATIONS);
    readings.forEach((r) => {
      if (r.location && r.location.trim().toLowerCase() !== 'uno-q-beacon') {
        seen.add(r.location);
      }
    });
    return Array.from(seen);
  }, [readings]);

  const locReadings = useMemo(
    () => readings.filter((r) => (r.location || '').toLowerCase() === selectedLoc.toLowerCase()),
    [readings, selectedLoc]
  );

  const today = useMemo(
    () =>
      locReadings
        .slice(0, 40)
        .reverse()
        .map((r) => ({
          time: formatTime(r.timestamp),
          noise: r.noise,
          airQuality: r.co2_ppm,
        })),
    [locReadings]
  );

  const week = useMemo(() => {
    const byDay = {};
    locReadings.forEach((r) => {
      const d = new Date(r.timestamp);
      if (Number.isNaN(d.getTime())) return;
      const day = DAYS[d.getDay()];
      if (!byDay[day]) byDay[day] = { day, noiseSum: 0, airSum: 0, airCount: 0, count: 0 };
      byDay[day].noiseSum += r.noise;
      byDay[day].count += 1;
      if (r.co2_ppm != null) {
        byDay[day].airSum += r.co2_ppm;
        byDay[day].airCount += 1;
      }
    });
    return ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
      .filter((d) => byDay[d])
      .map((d) => ({
        day: d,
        noise: Math.round(byDay[d].noiseSum / byDay[d].count),
        airQuality: byDay[d].airCount ? Math.round(byDay[d].airSum / byDay[d].airCount) : 0,
      }));
  }, [locReadings]);

  const latest = today[today.length - 1] ?? {};

  return (
    <main className="mx-auto max-w-6xl px-6 py-10">
      <h1 className="text-3xl font-bold text-slate-900">Room Conditions</h1>
      <div className="mt-2 h-1 w-16 rounded bg-emerald-500" />

      <div className="mt-6 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="controller" className="block text-sm font-medium text-slate-700">
            Choose a location
          </label>
          <select
            id="controller"
            value={selectedLoc}
            onChange={(e) => setSelectedLoc(e.target.value)}
            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 sm:w-80"
          >
            {locations.map((loc) => (
              <option key={loc} value={loc}>{loc}</option>
            ))}
          </select>
        </div>
        {error && (
          <p className="text-sm text-amber-700">{error}</p>
        )}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <MicroControllerCard
          name={selectedLoc}
          location="MTU Cork"
          noise={latest.noise ?? null}
          airQuality={latest.airQuality ?? null}
          updatedAt={latest.time}
        />
        <InterpretationBox noise={latest.noise ?? null} airQuality={latest.airQuality ?? null} />
      </div>

      <div className="mt-6 space-y-6">
        <DayChart data={today} />
        <WeeklyAverages data={week} />
      </div>
    </main>
  );
}
