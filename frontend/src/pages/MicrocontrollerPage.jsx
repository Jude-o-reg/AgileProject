// src/pages/MicrocontrollerPage.jsx
import { useState } from 'react';
import { controllers, sensorData } from '../data/SensorData';
import MicroControllerCard from '../components/MicroControllerCard';
import InterpretationBox from '../components/InterpretationBox';
import DayChart from '../components/DayChart';
import WeeklyAverages from '../components/WeeklyAverages';
export default function MicrocontrollerPage() {
  const [selectedId, setSelectedId] = useState(controllers[0].id);

  // Everything below is derived from selectedId
  const controller = controllers.find((c) => c.id === selectedId);
  const { today, week } = sensorData[selectedId];
  const latest = today[today.length - 1] ?? {};

  return (
    <main className="mx-auto max-w-6xl px-6 py-10">
      <h1 className="text-3xl font-bold text-slate-900">Room Conditions</h1>
      <div className="mt-2 h-1 w-16 rounded bg-emerald-500" />

      <div className="mt-6">
        <label htmlFor="controller" className="block text-sm font-medium text-slate-700">
          Choose a controller
        </label>
        <select
          id="controller"
          value={selectedId}
          onChange={(e) => setSelectedId(e.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 sm:w-80"
        >
          {controllers.map((c) => (
            <option key={c.id} value={c.id}>{c.name} – {c.location}</option>
          ))}
        </select>
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <MicroControllerCard
          name={controller.name}
          location={controller.location}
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
