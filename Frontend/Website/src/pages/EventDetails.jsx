// src/pages/EventDetails.jsx
import { useParams, Link } from 'react-router-dom';
import { events } from '../data/Events';

export default function EventDetails() {
  const { id } = useParams();
  const event = events.find((e) => e.id === id);

  if (!event) {
    return (
      <main className="mx-auto max-w-3xl px-6 py-10">
        <h1 className="text-2xl font-bold">Event not found</h1>
        <Link to="/events" className="mt-4 inline-block text-emerald-600 hover:underline">← Back to events</Link>
      </main>
    );
  }

  const formattedDate = new Date(event.date).toLocaleDateString('en-IE', {
    weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  });

  return (
    <main className="mx-auto max-w-3xl px-6 py-10">
      <Link to="/events" className="text-emerald-600 hover:underline">← Back to events</Link>
      <img
        src={event.image}
        alt={event.title}
        className="mt-4 aspect-video w-full rounded-2xl object-cover shadow-lg"
      />
      <h1 className="mt-6 text-3xl font-bold text-slate-900">{event.title}</h1>
      <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-slate-700">
        <dt className="font-semibold">Date</dt><dd>{formattedDate}</dd>
        <dt className="font-semibold">Time</dt><dd>{event.time}</dd>
        <dt className="font-semibold">Location</dt><dd>{event.location}</dd>
      </dl>
      <p className="mt-6 text-lg leading-relaxed text-slate-600">{event.description}</p>
    </main>
  );
}
