// src/components/EventCard.jsx
import { Link } from 'react-router-dom';

export default function EventCard({ id, title, image, shortDescription, location, date, time }) {
  const formattedDate = new Date(date).toLocaleDateString('en-IE', {
    weekday: 'short', day: 'numeric', month: 'short',
  });

  return (
    <Link
      to={`/events/${id}`}
      className="group block overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm transition-shadow hover:shadow-md"
    >
      <div className="overflow-hidden">
        <img
          src={image}
          alt={title}
          className="aspect-[4/3] w-full object-cover transition-transform duration-300 group-hover:scale-105"
        />
      </div>
      <div className="p-4">
        <p className="text-sm font-medium text-emerald-600">{formattedDate} · {time}</p>
        <h2 className="mt-1 text-lg font-semibold text-slate-900">{title}</h2>
        <p className="mt-1 line-clamp-2 text-sm text-slate-600">{shortDescription}</p>
        <p className="mt-2 text-sm text-slate-500">{location}</p>
      </div>
    </Link>
  );
}
