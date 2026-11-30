// src/components/MicroControllerCard.jsx
import SensorReading from './SensorReading';

export default function MicroControllerCard({ name, location, noise, airQuality, updatedAt }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <header className="mb-2">
        <h2 className="text-xl font-semibold text-slate-900">{name}</h2>
        <p className="text-slate-500">
          {location}{updatedAt ? ` · last reading ${updatedAt}` : ''}
        </p>
      </header>

      <SensorReading sensor="noise" value={noise} />
      <SensorReading sensor="airQuality" value={airQuality} />
    </section>
  );
}
