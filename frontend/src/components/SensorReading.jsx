const LEVEL_STYLES = {
    good: { text: 'Good', badge: 'bg-green-100 text-green-800', dot: 'bg-green-500' },
    ok:   { text: 'OK',   badge: 'bg-amber-100 text-amber-800', dot: 'bg-amber-500' },
    bad:  { text: 'Bad',  badge: 'bg-red-100 text-red-800',     dot: 'bg-red-500' },
};

const NO_DATA = { text: 'No data', badge: 'bg-gray-100 text-gray-500', dot: 'bg-gray-400' };

export default function SensorReading({ label, level }) {
    const { text, badge, dot } = LEVEL_STYLES[level] ?? NO_DATA;

    return (
        <div className="flex items-center justify-between border-t border-gray-200 py-3">
            <span className="text-gray-600">{label}</span>
            <span className={`flex items-center gap-2 rounded-full px-3 py-1 text-sm font-semibold ${badge}`}>
        <span className={`h-2.5 w-2.5 rounded-full ${dot}`} />
                {text}
      </span>
        </div>
    );
}