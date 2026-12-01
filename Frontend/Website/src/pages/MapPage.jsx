// src/pages/MapPage.jsx

// Paste your map's embed URL here. Leave it empty to show the placeholder.
const MAP_URL =
    'https://www.openstreetmap.org/export/embed.html?bbox=-8.5450,51.8790,-8.5200,51.8900&layer=mapnik';

const LEGEND = [
    { label: 'Study & social spaces', color: '#6cc08b' },
    { label: 'Classrooms / lecture halls', color: '#e8a33d' },
    { label: 'Offices & staff', color: '#a58bd1' },
    { label: 'Toilets & showers', color: '#7fb3d5' },
    { label: 'Stairs & lifts', color: '#f5b7b1' },
    { label: 'Corridors', color: '#fde9c8' },
    { label: 'Other / storage', color: '#d9d9d9' },
];

const SENSOR_LEGEND = [
    { label: 'Good (not loud, CO₂ < 800 ppm)', color: '#22c55e' },
    { label: 'Medium (CO₂ 800–1199 ppm)', color: '#f59e0b' },
    { label: 'Bad (loud or CO₂ ≥ 1200 ppm)', color: '#ef4444' },
    { label: 'No recent reading', color: '#94a3b8' },
    { label: 'No sensor in room', color: '#e5e7eb' },
];

const SENSOR_LOCATIONS = [
    'Le Cheile Ground Floor',
    'Le Cheile First Floor',
    'Overflow Canteen',
];

export default function MapPage() {
    return (
        <main className="mx-auto max-w-6xl px-6 py-10">
            <h1 className="text-3xl font-bold text-slate-900">Campus Map</h1>
            <div className="mt-2 h-1 w-16 rounded bg-emerald-500" />
            <p className="mt-4 text-slate-600">
                Find rooms, study spaces and facilities around campus.
            </p>

            <div className="mt-8 grid gap-6 lg:grid-cols-[1fr_320px]">
                {/* MAP FRAME */}
                <section className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-100 shadow-sm">
                    {MAP_URL ? (
                        <iframe
                            src="http://localhost:5000/"
                            title="MTU campus map"
                            className="h-[420px] w-full border-0 md:h-[560px]"
                            loading="lazy"
                        />
                    ) : (
                        <div className="flex h-[420px] items-center justify-center text-slate-500 md:h-[560px]">
                            Map will go here
                        </div>
                    )}
                </section>

                {/* SIDE PANEL */}
                <aside className="space-y-6">
                    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                        <h2 className="text-lg font-semibold text-slate-900">Sensor rooms</h2>
                        <ul className="mt-2 list-disc space-y-1 pl-4 text-sm text-slate-600">
                            {SENSOR_LOCATIONS.map((loc) => (
                                <li key={loc}>{loc}</li>
                            ))}
                        </ul>
                        <p className="mt-3 text-xs text-slate-500">
                            Click any room on the map to see its details, or use the level buttons on the top-right to switch floors.
                        </p>
                    </section>

                    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                        <h2 className="text-lg font-semibold text-slate-900">Legend</h2>
                        <p className="mt-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
                            Room types
                        </p>
                        <ul className="mt-2 space-y-2">
                            {LEGEND.map((item) => (
                                <li key={item.label} className="flex items-center gap-3 text-sm text-slate-700">
                                    <span
                                        className="h-3 w-3 shrink-0 rounded-full border border-slate-300"
                                        style={{ backgroundColor: item.color }}
                                    />
                                    {item.label}
                                </li>
                            ))}
                        </ul>

                        <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-slate-400">
                            Sensor status
                        </p>
                        <ul className="mt-2 space-y-2">
                            {SENSOR_LEGEND.map((item) => (
                                <li key={item.label} className="flex items-center gap-3 text-sm text-slate-700">
                                    <span
                                        className="h-3 w-3 shrink-0 rounded-full border border-slate-300"
                                        style={{ backgroundColor: item.color }}
                                    />
                                    {item.label}
                                </li>
                            ))}
                        </ul>
                    </section>
                </aside>
            </div>
        </main>
    );
}
