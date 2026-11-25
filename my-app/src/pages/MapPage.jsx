// src/pages/MapPage.jsx

// Paste your map's embed URL here. Leave it empty to show the placeholder.
const MAP_URL =
    'https://www.openstreetmap.org/export/embed.html?bbox=-8.5450,51.8790,-8.5200,51.8900&layer=mapnik';

const LEGEND = [
    { label: 'Study spaces', dot: 'bg-emerald-500' },
    { label: 'Lecture halls', dot: 'bg-indigo-500' },
    { label: 'Food and drink', dot: 'bg-amber-500' },
    { label: 'Services', dot: 'bg-slate-500' },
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
                        <h2 className="text-lg font-semibold text-slate-900">Room details</h2>
                        <p className="mt-2 text-sm text-slate-500">
                            Select a location on the map to see its details here.
                        </p>
                    </section>

                    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                        <h2 className="text-lg font-semibold text-slate-900">Legend</h2>
                        <ul className="mt-3 space-y-2">
                            {LEGEND.map((item) => (
                                <li key={item.label} className="flex items-center gap-3 text-sm text-slate-700">
                                    <span className={`h-3 w-3 rounded-full ${item.dot}`} />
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
