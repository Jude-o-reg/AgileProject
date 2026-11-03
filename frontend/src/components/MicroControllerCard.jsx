import SensorReading from './SensorReading';
import { getLevel } from '../utils/SensorLevels';

export default function MicrocontrollerCard({ name, location, noise, airQuality }) {
    return (
        <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
            <header className="mb-4">
                <h2 className="text-xl font-semibold">{name}</h2>
                <p className="text-gray-500">{location}</p>
            </header>

            <SensorReading label="Noise level" level={getLevel('noise', noise)} />
            <SensorReading label="Air quality" level={getLevel('airQuality', airQuality)} />
        </section>
    );
}