// src/components/WeeklyAverages.jsx
import { SENSORS, LEVEL_STYLES, NO_DATA, getLevel } from '../utils/SensorLevels';
import LevelBadge from './LevelBadge';

export default function WeeklyAverages({ data }) {
  if (!data || data.length === 0) {
    return (
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-xl font-semibold text-slate-900">This week's average</h2>
        <p className="mt-2 text-sm text-slate-500">No readings recorded this week yet.</p>
      </section>
    );
  }
  const average = (key) => Math.round(data.reduce((sum, d) => sum + (d[key] ?? 0), 0) / data.length);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-xl font-semibold text-slate-900">This week's average</h2>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        {Object.entries(SENSORS).map(([key, s]) => {
          const avg = average(key);
          return (
            <div key={key} className="flex items-center justify-between rounded-lg bg-slate-50 p-4">
              <div>
                <p className="text-sm text-slate-600">{s.label}</p>
                {s.showValue && (
                  <p className="text-2xl font-semibold text-slate-900">{avg} {s.unit}</p>
                )}
              </div>
              <LevelBadge level={getLevel(key, avg)} />
            </div>
          );
        })}
      </div>

      <div className="mt-4 grid grid-cols-7 gap-2">
        {data.map((d) => (
          <div key={d.day} className="rounded-lg bg-slate-50 p-2 text-center text-xs text-slate-700">
            <p className="font-semibold">{d.day}</p>
            {Object.entries(SENSORS).map(([key, s]) => {
              const level = getLevel(key, d[key]);
              const style = LEVEL_STYLES[level] ?? NO_DATA;
              return (
                <p key={key} className="mt-1 flex items-center justify-center gap-1">
                  <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                  {s.showValue ? d[key] : style.text}
                </p>
              );
            })}
          </div>
        ))}
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Top row of each day is noise (Good or Bad), bottom row is CO₂ (ppm).
      </p>
    </section>
  );
}
