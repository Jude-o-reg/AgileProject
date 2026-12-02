// src/components/DayChart.jsx
import { useState } from 'react';
import {
    ResponsiveContainer, LineChart, Line, BarChart, Bar, Cell, XAxis, YAxis,
    CartesianGrid, Tooltip, ReferenceLine,
} from 'recharts';
import { SENSORS, getLevel } from '../utils/SensorLevels';
export default function DayChart({ data }) {
  const [sensor, setSensor] = useState('noise');
  const { label, unit, good, medium, showValue } = SENSORS[sensor];

  // Sensors without figures are drawn as bars (1 = Good, 0.3 = Bad so red bars stay visible)
  const chartData = showValue
    ? data
    : data.map((d) => {
        const isGood = getLevel(sensor, d[sensor]) === 'good';
        return { ...d, [sensor]: isGood ? 1 : 0.3, isGood };
      });

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-semibold text-slate-900">Today</h2>
        <div className="flex gap-2">
          {Object.entries(SENSORS).map(([key, s]) => (
            <button
              key={key}
              onClick={() => setSensor(key)}
              className={`rounded-full px-3 py-1 text-sm ${
                key === sensor ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-4 h-64">
        <ResponsiveContainer width="100%" height="100%">
          {showValue ? (
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="time" />
              <YAxis unit={` ${unit}`} width={70} domain={[0, (max) => Math.max(max, medium + 10)]} />
              <Tooltip formatter={(v) => [`${v} ${unit}`, label]} />
              <ReferenceLine y={good} stroke="#22c55e" strokeDasharray="4 4" />
              <ReferenceLine y={medium} stroke="#ef4444" strokeDasharray="4 4" />
              <Line
                type="monotone"
                dataKey={sensor}
                stroke="#059669"
                strokeWidth={2}
                dot={false}
                connectNulls
              />
            </LineChart>
          ) : (
            <BarChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="time" />
              <YAxis
                width={70}
                domain={[0, 1.1]}
                ticks={[0.3, 1]}
                tickFormatter={(v) => (v === 1 ? 'Good' : 'Bad')}
              />
              <Tooltip formatter={(v) => [v === 1 ? 'Good' : 'Bad', label]} />
              <Bar dataKey={sensor} radius={[4, 4, 0, 0]}>
                {chartData.map((entry, idx) => (
                  <Cell key={idx} fill={entry.isGood ? '#22c55e' : '#ef4444'} />
                ))}
              </Bar>
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>

      <p className="mt-2 text-xs text-slate-500">
        {showValue
          ? `Green line: good up to ${good} ${unit}. Red line: bad above ${medium} ${unit}.`
          : 'Good means quiet enough to study. Bad means too loud.'}
      </p>
    </section>
  );
}
