// src/components/SensorReading.jsx
import { SENSORS, LEVEL_STYLES, getLevel, getRangeText } from '../utils/SensorLevels';
import LevelBadge from './LevelBadge';

export default function SensorReading({ sensor, value }) {
  const { label, unit, showValue } = SENSORS[sensor];
  const level = getLevel(sensor, value);

  return (
    <div className="border-t border-slate-200 py-4">
      <div className="flex items-center justify-between">
        <div>
          <p className={showValue ? 'text-slate-600' : 'text-lg font-semibold text-slate-900'}>{label}</p>
          {showValue && (
            <p className="text-2xl font-semibold text-slate-900">
              {value != null ? `${value} ${unit}` : `-- ${unit}`}
            </p>
          )}
        </div>
        <LevelBadge level={level} />
      </div>

      {showValue && (
        <div className="mt-3 flex flex-wrap gap-2">
          {['good', 'medium', 'bad'].map((l) => (
            <span
              key={l}
              className={`rounded px-2 py-0.5 text-xs ${
                l === level ? `${LEVEL_STYLES[l].badge} font-semibold` : 'bg-slate-100 text-slate-500'
              }`}
            >
              {LEVEL_STYLES[l].text}: {getRangeText(sensor, l)}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
