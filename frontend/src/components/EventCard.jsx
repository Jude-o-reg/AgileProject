export default function EventCard({ title, image, shortDescription, location, date, time }) {
    const formattedDate = new Date(date).toLocaleDateString('en-IE', {
        weekday: 'short',
        day: 'numeric',
        month: 'short',
    });

    return (
        <article className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <img
                src={image}
                alt={title}
                className="aspect-[4/3] w-full object-cover"
            />
            <div className="p-4">
                <p className="text-sm font-medium text-emerald-600">
                    {formattedDate} · {time}
                </p>
                <h2 className="mt-1 text-lg font-semibold text-slate-900">{title}</h2>
                <p className="mt-1 text-sm text-slate-600">{shortDescription}</p>
                <p className="mt-2 text-sm text-slate-500">{location}</p>
            </div>
        </article>
    );
}