// src/components/InterpretationBox.jsx
import { getInterpretation } from '../utils/SensorLevels';
export default function InterpretationBox({ noise, airQuality }) {
  const { headline, details } = getInterpretation(noise, airQuality);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-xl font-semibold text-slate-900">What this means</h2>
      <p className="mt-3 text-lg font-medium text-emerald-700">{headline}</p>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-slate-600">
        {details.map((line) => <li key={line}>{line}</li>)}
      </ul>
    </section>
  );
}
