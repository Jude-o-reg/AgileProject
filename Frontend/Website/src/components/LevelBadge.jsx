// src/components/LevelBadge.jsx
import { LEVEL_STYLES, NO_DATA } from '../utils/SensorLevels';
export default function LevelBadge({ level }) {
  const { text, badge, dot } = LEVEL_STYLES[level] ?? NO_DATA;
  return (
    <span className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-sm font-semibold ${badge}`}>
      <span className={`h-2.5 w-2.5 rounded-full ${dot}`} />
      {text}
    </span>
  );
}
