import { events } from '../data/events';
import EventCard from '../components/EventCard';

export default function EventsPage() {
    return (
        <main className="mx-auto max-w-6xl p-6">
            <h1 className="text-3xl font-bold">What's On</h1>
            <p className="mt-2 text-gray-600">Events happening around campus.</p>

            <div className="mt-6 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
                {events.map((event) => (
                    <EventCard key={event.id} {...event} />
                ))}
            </div>
        </main>
    );
}